"""Interactive PTY WebSocket route."""

from __future__ import annotations

import asyncio
import hmac
import json
import shlex
import uuid
from contextlib import suppress
from typing import Any

from docker.errors import APIError
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from lab_sandboxd import state
from lab_sandboxd.config import LOG, TOKEN
from lab_sandboxd.docker_client import client
from lab_sandboxd.state import _container, _ensure_running, _sandboxes

router = APIRouter()


def _pty_open(
    cid: str, argv: list[str], cwd: str, cols: int, rows: int, pty_token: str
):
    pidfile = f"/tmp/.sandboxd-pty-{pty_token}.pid"
    cancel = f"/tmp/.sandboxd-pty-{pty_token}.cancel"
    # Record the shell PID before exec so the API can kill it when the
    # WebSocket closes (gVisor does not deliver SIGHUP on socket close).
    wrapped = [
        "/bin/sh",
        "-c",
        f'echo $$ > {pidfile}; [ -f {cancel} ] && exit 0; exec "$@"',
        "sh",
        *argv,
    ]
    exec_id = client.api.exec_create(cid, wrapped, stdin=True, tty=True, workdir=cwd)
    sock = client.api.exec_start(exec_id, socket=True, tty=True)
    with suppress(APIError):
        client.api.exec_resize(exec_id, height=rows, width=cols)
    return exec_id, sock


def _pty_kill(rec: dict[str, Any], pty_token: str) -> None:
    pidfile = f"/tmp/.sandboxd-pty-{pty_token}.pid"
    cancel = f"/tmp/.sandboxd-pty-{pty_token}.cancel"
    script = (
        f"touch {cancel}; "
        f"p=$(cat {pidfile} 2>/dev/null); "
        f'if [ -n "$p" ]; then '
        f"g=$(cut -d' ' -f5 /proc/$p/stat 2>/dev/null); "
        f'[ -n "$g" ] && kill -9 -- -$g 2>/dev/null; '
        f"kill -9 $p 2>/dev/null; fi; "
        f"rm -f {pidfile} {cancel}"
    )
    try:
        _container(rec).exec_run(["sh", "-c", script])
    except Exception as exc:  # noqa: BLE001
        LOG.debug("pty cleanup failed for %s: %s", rec.get("id"), exc)


def _pty_token(ws: WebSocket) -> str:
    auth = ws.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    key = ws.headers.get("x-api-key", "").strip()
    if key:
        return key
    # browsers can pass the token through a subprotocol: ["bearer", "<token>"]
    proto = ws.headers.get("sec-websocket-protocol", "")
    parts = [p.strip() for p in proto.split(",") if p.strip()]
    if len(parts) >= 2 and parts[0].lower() == "bearer":
        return parts[1]
    return ws.query_params.get("token", "")


@router.websocket("/v1/sandboxes/{sid}/pty")
async def pty_session(websocket: WebSocket, sid: str):
    proto = websocket.headers.get("sec-websocket-protocol", "")
    parts = [p.strip() for p in proto.split(",") if p.strip()]
    subprotocol = "bearer" if parts and parts[0].lower() == "bearer" else None
    await websocket.accept(subprotocol=subprotocol)

    if not hmac.compare_digest(_pty_token(websocket), TOKEN):
        await websocket.close(code=4401, reason="unauthorized")
        return
    rec = _sandboxes.get(sid)
    if not rec:
        await websocket.close(code=4404, reason="sandbox not found")
        return

    assert state._pty_slots is not None
    try:
        await asyncio.wait_for(state._pty_slots.acquire(), timeout=0.1)
    except TimeoutError:
        await websocket.send_text(
            json.dumps({"type": "error", "error": "pty limit reached"})
        )
        await websocket.close(code=4429, reason="pty limit reached")
        return

    sock = None
    raw = None
    pty_token = uuid.uuid4().hex
    opened = False
    try:
        c = await asyncio.to_thread(_ensure_running, rec)
        shell = websocket.query_params.get("cmd", "/bin/bash -i")
        argv = shlex.split(shell) or ["/bin/bash", "-i"]
        cwd = websocket.query_params.get("cwd", "/workspace")
        try:
            cols = max(20, min(int(websocket.query_params.get("cols", "120")), 500))
            rows = max(5, min(int(websocket.query_params.get("rows", "30")), 200))
        except ValueError:
            cols, rows = 120, 30

        exec_id, sock = await asyncio.to_thread(
            _pty_open, c.id, argv, cwd, cols, rows, pty_token
        )
        opened = True
        raw = sock._sock
        raw.setblocking(False)
        loop = asyncio.get_running_loop()

        async def docker_to_ws():
            while True:
                try:
                    data = await loop.sock_recv(raw, 65536)
                except (ConnectionResetError, OSError):
                    return
                if not data:
                    return
                try:
                    await websocket.send_bytes(data)
                except Exception:
                    return

        async def ws_to_docker():
            while True:
                try:
                    msg = await websocket.receive()
                except (WebSocketDisconnect, RuntimeError):
                    return
                if msg.get("type") == "websocket.disconnect":
                    return
                chunk = msg.get("bytes")
                if chunk is not None:
                    await loop.sock_sendall(raw, chunk)
                    continue
                text = msg.get("text")
                if text is None:
                    continue
                # text frames starting with "{" are control messages;
                # send binary frames if you need to type literal JSON.
                if text.startswith("{"):
                    try:
                        ctrl = json.loads(text)
                    except ValueError:
                        ctrl = None
                    if isinstance(ctrl, dict) and ctrl.get("type") == "resize":
                        with suppress(APIError, ValueError):
                            await asyncio.to_thread(
                                client.api.exec_resize,
                                exec_id,
                                height=int(ctrl.get("rows", rows)),
                                width=int(ctrl.get("cols", cols)),
                            )
                        continue
                    if isinstance(ctrl, dict) and ctrl.get("type") == "input":
                        await loop.sock_sendall(raw, str(ctrl.get("data", "")).encode())
                        continue
                await loop.sock_sendall(raw, text.encode())

        tasks = {
            asyncio.create_task(docker_to_ws()),
            asyncio.create_task(ws_to_docker()),
        }
        _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        with suppress(Exception):
            await websocket.close(code=1000)
    except Exception as exc:  # noqa: BLE001
        LOG.warning("pty setup failed for %s: %s", sid, exc)
        try:
            await websocket.send_text(json.dumps({"type": "error", "error": str(exc)}))
            await websocket.close(code=1011, reason="pty setup failed")
        except Exception:
            pass
    finally:
        if raw is not None:
            with suppress(Exception):
                raw.close()
        if sock is not None:
            with suppress(Exception):
                sock.close()
        if opened:
            with suppress(Exception):
                await asyncio.to_thread(_pty_kill, rec, pty_token)
        state._pty_slots.release()
