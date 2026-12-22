#!/usr/bin/env python3
"""sandboxd client SDK (standard library only).

Vendor this file into your agent project, or publish it as an internal package.

    from sandbox_client import SandboxClient

    sb = SandboxClient(
        base_url=os.environ["SANDBOXD_URL"],   # http://10.8.0.14:8088
        token=os.environ["SANDBOXD_TOKEN"],
    )
    with sb.sandbox(image="python:3.11-slim", ttl_seconds=900) as box:
        r = sb.exec(box["id"], "python -V")
        print(r.exit_code, r.stdout)
        sb.upload(box["id"], "input.csv", b"a,b\\n1,2\\n")
        print(sb.download(box["id"], "input.csv"))
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from typing import Any

__all__ = ["SandboxClient", "ExecResult", "SandboxAPIError"]


class SandboxAPIError(RuntimeError):
    """Raised for a non-2xx response from sandboxd."""

    def __init__(self, status: int, detail: str, path: str):
        self.status = status
        self.detail = detail
        self.path = path
        super().__init__(f"sandboxd {status} on {path}: {detail}")


@dataclass
class ExecResult:
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool
    truncated: bool
    duration_ms: int
    detached: bool = False
    exec_id: dict | None = None

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


class SandboxClient:
    def __init__(
        self,
        base_url: str,
        token: str | None = None,
        *,
        timeout: float = 30.0,
        max_retries: int = 2,
        retry_backoff: float = 0.5,
    ):
        self.base_url = base_url.rstrip("/")
        self.token = token or os.environ.get("SANDBOXD_TOKEN", "")
        if not self.token:
            raise ValueError(
                "sandboxd token is required (pass token= or set SANDBOXD_TOKEN)"
            )
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_backoff = retry_backoff

    # -- transport ---------------------------------------------------------
    def _request(
        self,
        method: str,
        path: str,
        *,
        body: Mapping[str, Any] | None = None,
        raw: bytes | None = None,
        timeout: float | None = None,
        idempotent: bool = True,
    ) -> tuple[bytes, str]:
        url = f"{self.base_url}{path}"
        data = None
        headers = {"Authorization": f"Bearer {self.token}"}
        if raw is not None:
            data = raw
            headers["Content-Type"] = "application/octet-stream"
        elif body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"

        attempts = self.max_retries + 1 if idempotent else 1
        last_exc: BaseException | None = None
        for attempt in range(attempts):
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            try:
                with urllib.request.urlopen(
                    req, timeout=timeout or self.timeout
                ) as resp:
                    return resp.read(), resp.headers.get("Content-Type", "")
            except urllib.error.HTTPError as exc:
                payload = exc.read()
                detail = payload.decode("utf-8", "replace")
                try:
                    parsed = json.loads(detail)
                    detail = str(parsed.get("detail", detail))
                except ValueError:
                    pass
                if exc.code in (502, 503, 504) and attempt + 1 < attempts:
                    last_exc = exc
                    time.sleep(self.retry_backoff * (2**attempt))
                    continue
                raise SandboxAPIError(exc.code, detail, path) from exc
            except (urllib.error.URLError, TimeoutError) as exc:
                last_exc = exc
                if attempt + 1 < attempts:
                    time.sleep(self.retry_backoff * (2**attempt))
                    continue
                raise SandboxAPIError(0, f"connection failed: {exc}", path) from exc
        raise SandboxAPIError(0, f"connection failed: {last_exc}", path)

    def _json(self, method: str, path: str, **kwargs) -> Any:
        payload, _ = self._request(method, path, **kwargs)
        if not payload:
            return None
        return json.loads(payload)

    # -- lifecycle ---------------------------------------------------------
    def health(self) -> dict:
        return self._json("GET", "/healthz")

    def create(
        self,
        image: str = "python:3.11-slim",
        *,
        ttl_seconds: int = 1800,
        network: bool = True,
        memory_mb: int | None = None,
        cpus: float | None = None,
        owner: str = "",
        env: Mapping[str, str] | None = None,
        sandbox_id: str | None = None,
        egress: Mapping[str, Any] | None = None,
    ) -> dict:
        body: dict[str, Any] = {
            "image": image,
            "ttl_seconds": ttl_seconds,
            "network": network,
            "owner": owner,
            "env": dict(env or {}),
        }
        if memory_mb is not None:
            body["memory_mb"] = memory_mb
        if cpus is not None:
            body["cpus"] = cpus
        if sandbox_id is not None:
            body["sandbox_id"] = sandbox_id
        if egress is not None:
            body["egress"] = dict(egress)
        # create is not idempotent: never retry automatically
        return self._json("POST", "/v1/sandboxes", body=body, idempotent=False)

    def list(self, **params) -> dict:
        query = urllib.parse.urlencode(params)
        return self._json("GET", "/v1/sandboxes" + (f"?{query}" if query else ""))

    def get(self, sandbox_id: str) -> dict:
        return self._json("GET", f"/v1/sandboxes/{sandbox_id}")

    def delete(self, sandbox_id: str) -> dict:
        return self._json("DELETE", f"/v1/sandboxes/{sandbox_id}")

    def extend(self, sandbox_id: str, ttl_seconds: int) -> dict:
        return self._json(
            "POST",
            f"/v1/sandboxes/{sandbox_id}/extend",
            body={"ttl_seconds": ttl_seconds},
            idempotent=False,
        )

    @contextmanager
    def sandbox(self, **create_kwargs) -> Iterator[dict]:
        """Create a sandbox and always destroy it on exit."""
        box = self.create(**create_kwargs)
        try:
            yield box
        finally:
            with suppress(SandboxAPIError):
                self.delete(box["id"])

    # -- execution ---------------------------------------------------------
    def exec(
        self,
        sandbox_id: str,
        cmd: str | Sequence[str],
        *,
        timeout_seconds: int | None = 60,
        cwd: str = "/workspace",
        env: Mapping[str, str] | None = None,
        detach: bool = False,
        shell: bool | None = None,
    ) -> ExecResult:
        body: dict[str, Any] = {
            "cmd": cmd,
            "cwd": cwd,
            "env": dict(env or {}),
            "detach": detach,
        }
        if timeout_seconds is not None:
            body["timeout_seconds"] = timeout_seconds
        if shell is not None:
            body["shell"] = shell
        request_timeout = (timeout_seconds or 60) + 20
        data = self._json(
            "POST",
            f"/v1/sandboxes/{sandbox_id}/exec",
            body=body,
            timeout=request_timeout,
            idempotent=False,
        )
        if data.get("detached"):
            return ExecResult(
                exit_code=0,
                stdout="",
                stderr="",
                timed_out=False,
                truncated=False,
                duration_ms=0,
                detached=True,
                exec_id=data.get("exec_id"),
            )
        return ExecResult(
            exit_code=int(data.get("exit_code", -1)),
            stdout=data.get("stdout", ""),
            stderr=data.get("stderr", ""),
            timed_out=bool(data.get("timed_out", False)),
            truncated=bool(data.get("truncated", False)),
            duration_ms=int(data.get("duration_ms", 0)),
        )

    # -- interactive PTY ---------------------------------------------------
    def pty_url(
        self,
        sandbox_id: str,
        *,
        cmd: str = "/bin/bash -i",
        cwd: str = "/workspace",
        cols: int = 120,
        rows: int = 30,
    ) -> str:
        """Return the WebSocket URL for an interactive PTY session.

        Connect with the ``websockets`` package and pass ``auth_headers()``.
        Text frames are stdin; control frames look like
        ``{"type":"resize","cols":120,"rows":30}``.
        """
        base = self.base_url
        if base.startswith("https://"):
            ws_base = "wss://" + base[len("https://") :]
        elif base.startswith("http://"):
            ws_base = "ws://" + base[len("http://") :]
        else:
            ws_base = base
        query = urllib.parse.urlencode(
            {"cmd": cmd, "cwd": cwd, "cols": cols, "rows": rows}
        )
        return f"{ws_base}/v1/sandboxes/{sandbox_id}/pty?{query}"

    def auth_headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}"}

    # -- files -------------------------------------------------------------
    def upload(self, sandbox_id: str, path: str, data: bytes) -> dict:
        query = urllib.parse.urlencode({"path": path})
        return self._json(
            "PUT",
            f"/v1/sandboxes/{sandbox_id}/files?{query}",
            raw=data,
            timeout=max(self.timeout, 120),
            idempotent=False,
        )

    def download(self, sandbox_id: str, path: str) -> bytes:
        query = urllib.parse.urlencode({"path": path})
        payload, _ = self._request(
            "GET",
            f"/v1/sandboxes/{sandbox_id}/files?{query}",
            timeout=max(self.timeout, 120),
        )
        return payload

    def list_files(self, sandbox_id: str, path: str = "") -> dict:
        query = urllib.parse.urlencode({"path": path})
        return self._json("GET", f"/v1/sandboxes/{sandbox_id}/files/list?{query}")

    def delete_file(self, sandbox_id: str, path: str) -> dict:
        query = urllib.parse.urlencode({"path": path})
        return self._json("DELETE", f"/v1/sandboxes/{sandbox_id}/files?{query}")

    def logs(self, sandbox_id: str, tail: int = 200) -> dict:
        query = urllib.parse.urlencode({"tail": tail})
        return self._json("GET", f"/v1/sandboxes/{sandbox_id}/logs?{query}")

    # -- egress audit ------------------------------------------------------
    def egress_events(self, sandbox_id: str, since: int = 0, limit: int = 100) -> dict:
        query = urllib.parse.urlencode({"since": since, "limit": limit})
        return self._json("GET", f"/v1/sandboxes/{sandbox_id}/egress-events?{query}")

    def egress_stats(self, sandbox_id: str) -> dict:
        return self._json("GET", f"/v1/sandboxes/{sandbox_id}/egress-stats")

    def cleanup_egress_events(self, sandbox_id: str, up_to: int) -> dict:
        query = urllib.parse.urlencode({"up_to": up_to})
        return self._json(
            "DELETE",
            f"/v1/sandboxes/{sandbox_id}/egress-events?{query}",
            idempotent=False,
        )
