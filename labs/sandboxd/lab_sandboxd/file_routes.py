"""Workspace file routes."""

from __future__ import annotations

import asyncio
import io
import posixpath
import tarfile
from contextlib import suppress
from typing import Any

from docker.errors import APIError, DockerException, NotFound
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from lab_sandboxd.config import MAX_UPLOAD
from lab_sandboxd.state import _abs_ws, _ensure_running, _get, _now, _safe_rel

router = APIRouter()


def _mkdirs_sync(c, path: str) -> None:
    r = c.exec_run(["mkdir", "-p", "--", path], demux=True)
    if r.exit_code != 0:
        msg = (r.output[1] if isinstance(r.output, tuple) else b"") or b""
        raise HTTPException(
            status_code=500, detail=f"mkdir failed: {msg.decode('utf-8', 'replace')}"
        )


def _upload_sync(rec: dict[str, Any], rel: str, data: bytes) -> dict[str, Any]:
    c = _ensure_running(rec)
    abs_path = _abs_ws(rel)
    parent = posixpath.dirname(abs_path) or "/workspace"
    _mkdirs_sync(c, parent)

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        info = tarfile.TarInfo(name=posixpath.basename(abs_path))
        info.size = len(data)
        info.mode = 0o644
        info.mtime = int(_now())
        tar.addfile(info, io.BytesIO(data))
    try:
        c.put_archive(parent, buf.getvalue())
    except (APIError, DockerException) as exc:
        raise HTTPException(status_code=500, detail=f"upload failed: {exc}") from exc
    return {"path": "/workspace/" + rel if rel else "/workspace", "bytes": len(data)}


def _download_sync(rec: dict[str, Any], rel: str) -> bytes:
    c = _ensure_running(rec)
    abs_path = _abs_ws(rel)
    try:
        stream, stat = c.get_archive(abs_path)
    except NotFound:
        raise HTTPException(status_code=404, detail="file not found") from None
    except APIError as exc:
        raise HTTPException(
            status_code=400, detail=f"download failed: {exc.explanation or exc}"
        ) from exc

    size = stat.get("size", 0)
    if size > MAX_UPLOAD:
        with suppress(Exception):
            stream.close()
        raise HTTPException(status_code=413, detail=f"file too large ({size} bytes)")

    raw = b"".join(stream)
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:*") as tar:
            for member in tar.getmembers():
                if member.isfile():
                    fh = tar.extractfile(member)
                    if fh is None:
                        continue
                    data = fh.read(MAX_UPLOAD + 1)
                    if len(data) > MAX_UPLOAD:
                        raise HTTPException(status_code=413, detail="file too large")
                    return data
    except tarfile.TarError as exc:
        raise HTTPException(
            status_code=500, detail=f"archive read failed: {exc}"
        ) from exc
    raise HTTPException(status_code=404, detail="file not found in archive")


def _list_sync(rec: dict[str, Any], rel: str) -> dict[str, Any]:
    c = _ensure_running(rec)
    abs_path = _abs_ws(rel)
    fmt = "%f\t%y\t%s\t%T@\\n"
    r = c.exec_run(
        ["find", abs_path, "-mindepth", "1", "-maxdepth", "1", "-printf", fmt],
        demux=True,
    )
    if r.exit_code != 0:
        err = r.output[1] if isinstance(r.output, tuple) else b""
        raise HTTPException(
            status_code=404 if r.exit_code == 1 else 500,
            detail=f"list failed: {err.decode('utf-8', 'replace').strip()}",
        )
    out = r.output[0] if isinstance(r.output, tuple) else r.output
    entries = []
    for line in (out or b"").decode("utf-8", "replace").splitlines():
        parts = line.split("\t")
        if len(parts) != 4:
            continue
        name, ftype, size, mtime = parts
        entries.append(
            {
                "name": name,
                "type": {"f": "file", "d": "directory", "l": "symlink"}.get(
                    ftype, ftype
                ),
                "size": int(size) if size.isdigit() else 0,
                "mtime": float(mtime) if mtime else 0.0,
            }
        )
        if len(entries) >= 2000:
            break
    return {
        "path": "/workspace/" + rel if rel else "/workspace",
        "entries": sorted(entries, key=lambda e: (e["type"] != "directory", e["name"])),
        "truncated": len(entries) >= 2000,
    }


def _rm_sync(rec: dict[str, Any], rel: str) -> None:
    if not rel:
        raise HTTPException(status_code=400, detail="refusing to delete /workspace")
    c = _ensure_running(rec)
    r = c.exec_run(["rm", "-rf", "--", _abs_ws(rel)], demux=True)
    if r.exit_code != 0:
        raise HTTPException(status_code=500, detail="delete failed")


@router.put("/v1/sandboxes/{sid}/files")
async def upload_file(sid: str, request: Request, path: str = Query(...)):
    rec = _get(sid)
    rel = _safe_rel(path)
    if not rel:
        raise HTTPException(status_code=400, detail="path is required")
    data = await request.body()
    if len(data) > MAX_UPLOAD:
        raise HTTPException(
            status_code=413, detail=f"upload exceeds {MAX_UPLOAD} bytes"
        )
    return await asyncio.to_thread(_upload_sync, rec, rel, data)


@router.get("/v1/sandboxes/{sid}/files")
async def download_file(sid: str, path: str = Query(...)):
    rec = _get(sid)
    rel = _safe_rel(path)
    if not rel:
        raise HTTPException(status_code=400, detail="path is required")
    data = await asyncio.to_thread(_download_sync, rec, rel)
    name = posixpath.basename(rel)
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get("/v1/sandboxes/{sid}/files/list")
async def list_files(sid: str, path: str = Query("")):
    rec = _get(sid)
    rel = _safe_rel(path)
    return await asyncio.to_thread(_list_sync, rec, rel)


@router.delete("/v1/sandboxes/{sid}/files")
async def delete_file(sid: str, path: str = Query(...)):
    rec = _get(sid)
    rel = _safe_rel(path)
    await asyncio.to_thread(_rm_sync, rec, rel)
    return {"deleted": path}
