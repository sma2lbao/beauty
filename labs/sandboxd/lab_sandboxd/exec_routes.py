"""Command execution routes."""

from __future__ import annotations

import asyncio
import posixpath
import time
from typing import Any

from docker.errors import APIError
from fastapi import APIRouter, HTTPException

from lab_sandboxd import state
from lab_sandboxd.config import DEFAULT_EXEC_TIMEOUT, MAX_EXEC_TIMEOUT, MAX_OUTPUT
from lab_sandboxd.docker_client import client
from lab_sandboxd.models import ExecRequest
from lab_sandboxd.state import _clamp, _ensure_running, _get

router = APIRouter()


def _build_cmd(req: ExecRequest) -> list[str]:
    if isinstance(req.cmd, str):
        if req.shell is False:
            raise HTTPException(
                status_code=400, detail="string cmd requires shell=true"
            )
        cmd = ["/bin/sh", "-lc", req.cmd]
    else:
        if not req.cmd:
            raise HTTPException(status_code=400, detail="cmd must not be empty")
        cmd = list(req.cmd)
        if req.shell:
            cmd = ["/bin/sh", "-lc", " ".join(cmd)]
    return cmd


def _exec_sync(rec: dict[str, Any], req: ExecRequest) -> dict[str, Any]:
    c = _ensure_running(rec)

    if req.detach and req.timeout_seconds is None:
        timeout_s = None
    else:
        timeout_s = _clamp(
            req.timeout_seconds or DEFAULT_EXEC_TIMEOUT, 1, MAX_EXEC_TIMEOUT
        )
    cmd = _build_cmd(req)
    if timeout_s is not None and rec.get("has_timeout"):
        cmd = ["timeout", "-k", "2", f"{timeout_s}s", *cmd]
    cwd = req.cwd if req.cwd.startswith("/") else posixpath.join("/workspace", req.cwd)

    started = time.monotonic()
    try:
        exec_id = client.api.exec_create(
            c.id,
            cmd,
            stdout=True,
            stderr=True,
            workdir=cwd,
            environment=req.env or None,
        )
        if req.detach:
            client.api.exec_start(exec_id, detach=True)
            return {
                "exec_id": exec_id,
                "detached": True,
                "timeout_seconds": timeout_s,
            }
        stream = client.api.exec_start(exec_id, demux=True, stream=True)
    except APIError as exc:
        raise HTTPException(
            status_code=400, detail=f"exec failed: {exc.explanation or exc}"
        ) from exc

    out, err = bytearray(), bytearray()
    total = 0
    truncated = False
    for out_chunk, err_chunk in stream:
        for chunk, sink in ((out_chunk, out), (err_chunk, err)):
            if not chunk:
                continue
            remain = MAX_OUTPUT - total
            if remain <= 0:
                truncated = True
                continue
            if len(chunk) > remain:
                sink.extend(chunk[:remain])
                total += remain
                truncated = True
            else:
                sink.extend(chunk)
                total += len(chunk)

    try:
        info = client.api.exec_inspect(exec_id)
        exit_code = info.get("ExitCode")
    except APIError:
        exit_code = None
    if exit_code is None:
        exit_code = -1

    return {
        "exit_code": exit_code,
        "timed_out": exit_code == 124,
        "stdout": out.decode("utf-8", "replace"),
        "stderr": err.decode("utf-8", "replace"),
        "truncated": truncated,
        "duration_ms": int((time.monotonic() - started) * 1000),
        "timeout_seconds": timeout_s,
        "detached": False,
    }


@router.post("/v1/sandboxes/{sid}/exec")
async def exec_cmd(sid: str, req: ExecRequest):
    rec = _get(sid)
    assert state._exec_slots is not None
    async with state._exec_slots:
        return await asyncio.to_thread(_exec_sync, rec, req)
