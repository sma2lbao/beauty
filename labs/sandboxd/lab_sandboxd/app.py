#!/usr/bin/env python3
"""sandboxd — gVisor-backed sandbox service for AI agents.

HTTP API (Bearer token auth):
  POST   /v1/sandboxes                    create a sandbox
  GET    /v1/sandboxes                    list sandboxes
  GET    /v1/sandboxes/{id}               inspect one sandbox
  DELETE /v1/sandboxes/{id}               destroy sandbox + workspace
  POST   /v1/sandboxes/{id}/extend        extend TTL
  POST   /v1/sandboxes/{id}/exec          run a command
  PUT    /v1/sandboxes/{id}/files?path=   upload file (raw body)
  GET    /v1/sandboxes/{id}/files?path=   download file
  GET    /v1/sandboxes/{id}/files/list    list directory
  DELETE /v1/sandboxes/{id}/files?path=   delete path in workspace
  GET    /v1/sandboxes/{id}/logs          tail container logs
  WS     /v1/sandboxes/{id}/pty           interactive PTY shell
  GET    /healthz                         unauthenticated liveness
"""

from __future__ import annotations

import asyncio
import hmac
import os
import threading
from contextlib import asynccontextmanager

import uvicorn
from docker.errors import ImageNotFound
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from lab_sandboxd import (
    egress_routes,
    exec_routes,
    file_routes,
    pty_routes,
    sandbox_routes,
    state,
)
from lab_sandboxd.config import (
    AUDIT_ROOT,
    EGRESS_PROXY_ENABLED,
    IMAGES,
    LOG,
    MAX_CONCURRENT_EXECS,
    MAX_PTY_SESSIONS,
    MAX_SANDBOXES,
    NETWORK,
    PROXY_IMAGE,
    PROXY_SCRIPT,
    RUNTIME,
    TOKEN,
    WORKSPACE_ROOT,
    _int,
)
from lab_sandboxd.docker_client import client
from lab_sandboxd.lifecycle import _discover, _reaper
from lab_sandboxd.network import (
    apply_netfilter,
    ensure_egress_network,
    ensure_network,
    ensure_resolv_conf,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    state._exec_slots = asyncio.Semaphore(MAX_CONCURRENT_EXECS)
    state._pty_slots = asyncio.Semaphore(MAX_PTY_SESSIONS)
    state._stop.clear()
    client.ping()
    ensure_network()
    ensure_egress_network()
    apply_netfilter()
    os.makedirs(WORKSPACE_ROOT, exist_ok=True)
    os.makedirs(AUDIT_ROOT, exist_ok=True)
    ensure_resolv_conf()
    if EGRESS_PROXY_ENABLED:
        try:
            client.images.get(PROXY_IMAGE)
        except ImageNotFound:
            LOG.warning(
                "egress proxy image %s is not present; sandbox creation will fail",
                PROXY_IMAGE,
            )
        if not os.path.exists(PROXY_SCRIPT):
            LOG.warning("egress proxy script %s is missing", PROXY_SCRIPT)
    _discover()
    threading.Thread(target=_reaper, name="sandboxd-reaper", daemon=True).start()
    LOG.info(
        "sandboxd ready: network=%s runtime=%s max_sandboxes=%d "
        "images=%s egress_proxy=%s",
        NETWORK,
        RUNTIME,
        MAX_SANDBOXES,
        ",".join(IMAGES),
        EGRESS_PROXY_ENABLED,
    )
    yield
    state._stop.set()


app = FastAPI(title="sandboxd", version="1.0.0", lifespan=lifespan)


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    if request.url.path in ("/healthz", "/livez"):
        return await call_next(request)
    header = request.headers.get("authorization", "")
    api_key = request.headers.get("x-api-key", "")
    expected = f"Bearer {TOKEN}"
    if not (
        hmac.compare_digest(header, expected) or hmac.compare_digest(api_key, TOKEN)
    ):
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    return await call_next(request)


@app.get("/healthz")
async def healthz():
    try:
        client.ping()
        docker_ok = True
    except Exception:  # noqa: BLE001
        docker_ok = False
    with state._lock:
        count = len(state._sandboxes)
    return {
        "status": "ok" if docker_ok else "degraded",
        "docker": docker_ok,
        "runtime": RUNTIME,
        "sandboxes": count,
        "max_sandboxes": MAX_SANDBOXES,
        "egress_proxy_enabled": EGRESS_PROXY_ENABLED,
    }


app.include_router(sandbox_routes.router)
app.include_router(exec_routes.router)
app.include_router(file_routes.router)
app.include_router(egress_routes.router)
app.include_router(pty_routes.router)


if __name__ == "__main__":
    uvicorn.run(
        app,
        host=os.getenv("SANDBOXD_BIND", "127.0.0.1"),
        port=_int("SANDBOXD_PORT", 8088),
        log_level=os.getenv("SANDBOXD_LOG_LEVEL", "info").lower(),
        access_log=True,
    )
