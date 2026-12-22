"""Process state, persistence and container helpers."""

from __future__ import annotations

import asyncio
import json
import os
import posixpath
import threading
import time
from typing import Any

from docker.errors import APIError, NotFound
from fastapi import HTTPException

from lab_sandboxd.config import LOG, STATE_FILE
from lab_sandboxd.docker_client import client

_lock = threading.RLock()
_sandboxes: dict[str, dict[str, Any]] = {}
_stop = threading.Event()
_exec_slots: asyncio.Semaphore | None = None
_pty_slots: asyncio.Semaphore | None = None


def _now() -> float:
    return time.time()


def _persist() -> None:
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    tmp = f"{STATE_FILE}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_sandboxes, f)
    os.replace(tmp, STATE_FILE)


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def _get(sid: str) -> dict[str, Any]:
    with _lock:
        rec = _sandboxes.get(sid)
    if not rec:
        raise HTTPException(status_code=404, detail="sandbox not found")
    return rec


def _container(rec: dict[str, Any]):
    try:
        return client.containers.get(rec["container_id"])
    except NotFound:
        raise HTTPException(
            status_code=404, detail="sandbox container not found"
        ) from None


def _ensure_running(rec: dict[str, Any]):
    """Return the container, restarting it if it was stopped (e.g. OOM)."""
    c = _container(rec)
    c.reload()
    if c.status != "running":
        if rec["expires_at"] <= _now():
            raise HTTPException(status_code=410, detail="sandbox has expired")
        try:
            c.start()
            c.reload()
        except APIError as exc:
            raise HTTPException(
                status_code=409,
                detail=f"sandbox is {c.status}: {exc.explanation or exc}",
            ) from exc
        LOG.info("restarted stopped sandbox %s", rec["id"])
    rec["status"] = c.status
    return c


def _safe_rel(path: str) -> str:
    """Normalize a workspace-relative path and reject escapes."""
    if path is None:
        path = ""
    if path.startswith("/"):
        raise HTTPException(
            status_code=400, detail="path must be relative to /workspace"
        )
    norm = posixpath.normpath(path)
    if norm == ".":
        norm = ""
    if norm == ".." or norm.startswith("../"):
        raise HTTPException(status_code=400, detail="path escapes /workspace")
    return norm


def _abs_ws(rel: str) -> str:
    return posixpath.join("/workspace", rel) if rel else "/workspace"
