"""Sandbox lifecycle, inspection and log routes."""

from __future__ import annotations

import asyncio
import os
import shutil
import uuid
from contextlib import suppress
from typing import Any

from docker.errors import APIError, ImageNotFound, NotFound
from docker.types import Ulimit
from fastapi import APIRouter, HTTPException, Query

from lab_sandboxd.config import (
    AUDIT_ROOT,
    DEFAULT_CPUS,
    DEFAULT_MEMORY_MB,
    DEFAULT_TTL,
    EGRESS_PROXY_ENABLED,
    IMAGES,
    LOG,
    MAX_CPUS,
    MAX_MEMORY_MB,
    MAX_OUTPUT,
    MAX_SANDBOXES,
    MAX_TTL,
    NETWORK,
    PID_LIMIT,
    PROXY_PORT,
    RESOLV_CONF,
    RUNTIME,
    WORKSPACE_ROOT,
)
from lab_sandboxd.docker_client import client
from lab_sandboxd.egress import _cleanup_proxy_resources, _create_egress_proxy
from lab_sandboxd.egress_proxy import PolicyError, normalize_create_policy
from lab_sandboxd.lifecycle import _remove
from lab_sandboxd.models import CreateSandbox, ExtendRequest
from lab_sandboxd.network import (
    _apply_sbx_netfilter,
    _create_sbx_network,
    _sbx_chain_name,
)
from lab_sandboxd.state import (
    _clamp,
    _container,
    _get,
    _lock,
    _now,
    _persist,
    _sandboxes,
)

router = APIRouter()


def _validate_image(image: str) -> str:
    image = image.strip()
    if image not in IMAGES:
        raise HTTPException(
            status_code=400,
            detail=f"image not allowed; choose one of {IMAGES}",
        )
    return image


# ---- sandbox lifecycle ---------------------------------------------------
@router.post("/v1/sandboxes", status_code=201)
async def create_sandbox(body: CreateSandbox):
    image = _validate_image(body.image or IMAGES[0])
    memory_mb = _clamp(body.memory_mb or DEFAULT_MEMORY_MB, 128, MAX_MEMORY_MB)
    cpus = max(0.1, min(body.cpus or DEFAULT_CPUS, MAX_CPUS))
    ttl = _clamp(body.ttl_seconds or DEFAULT_TTL, 10, MAX_TTL)

    caller_id = body.sandbox_id
    if caller_id is not None:
        if len(caller_id) > 32:
            raise HTTPException(
                status_code=422, detail="sandbox_id must be at most 32 characters"
            )
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in caller_id):
            raise HTTPException(
                status_code=422, detail="sandbox_id contains control characters"
            )

    egress_mode = "deny"
    egress_policy: dict[str, Any] | None = None
    use_proxy = False
    if not EGRESS_PROXY_ENABLED:
        if body.egress is not None:
            raise HTTPException(
                status_code=422, detail="egress policy support is disabled"
            )
        egress_mode = "legacy_public" if body.network else "deny"
    else:
        if body.egress is not None:
            if body.network:
                raise HTTPException(
                    status_code=422,
                    detail="egress allowlist requires network=false",
                )
            try:
                egress_policy = normalize_create_policy(body.egress)
            except PolicyError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            egress_mode = "allowlist"
            use_proxy = True
        elif body.network:
            egress_mode = "public"
            egress_policy = {"mode": "public", "default": "deny", "rules": []}
            use_proxy = True
        else:
            egress_mode = "deny"

    with _lock:
        if len(_sandboxes) >= MAX_SANDBOXES:
            raise HTTPException(
                status_code=429,
                detail=f"sandbox limit reached ({MAX_SANDBOXES}); delete one first",
            )

    sid = uuid.uuid4().hex
    workspace = os.path.join(WORKSPACE_ROOT, sid)
    os.makedirs(workspace, exist_ok=True)
    labels = {
        "sandboxd.managed": "true",
        "sandboxd.role": "sandbox",
        "sandboxd.id": sid,
        "sandboxd.image": image,
        "sandboxd.created": str(_now()),
        "sandboxd.ttl": str(ttl),
        "sandboxd.network": "true" if body.network else "false",
        "sandboxd.memory_mb": str(memory_mb),
        "sandboxd.cpus": str(cpus),
        "sandboxd.owner": body.owner,
        "sandboxd.egress_mode": egress_mode,
        "sandboxd.caller_sandbox_id": caller_id or "",
    }
    rec: dict[str, Any] = {
        "id": sid,
        "image": image,
        "created_at": _now(),
        "ttl_seconds": ttl,
        "expires_at": _now() + ttl,
        "network": body.network,
        "memory_mb": memory_mb,
        "cpus": cpus,
        "owner": body.owner,
        "workspace": workspace,
        "egress_mode": egress_mode,
        "caller_sandbox_id": caller_id or "",
    }
    try:
        proxy_env: dict[str, str] = {}
        if use_proxy:
            rec["egress_policy"] = egress_policy
            rec["audit_dir"] = os.path.join(AUDIT_ROOT, sid)
            os.makedirs(rec["audit_dir"], exist_ok=True)
            _net, network_name, bridge = await asyncio.to_thread(
                _create_sbx_network, sid
            )
            rec["network_name"] = network_name
            rec["bridge"] = bridge
            rec["iptables_chain"] = _sbx_chain_name(sid)
            proxy, proxy_ip = await asyncio.to_thread(
                _create_egress_proxy,
                sid,
                egress_policy,
                caller_id or "",
                rec["audit_dir"],
                network_name,
            )
            rec["proxy_id"] = proxy.id
            rec["proxy_ip"] = proxy_ip
            await asyncio.to_thread(_apply_sbx_netfilter, rec)
            proxy_url = f"http://{proxy_ip}:{PROXY_PORT}"
            proxy_env = {
                "HTTP_PROXY": proxy_url,
                "HTTPS_PROXY": proxy_url,
                "ALL_PROXY": proxy_url,
                "http_proxy": proxy_url,
                "https_proxy": proxy_url,
                "all_proxy": proxy_url,
                "NO_PROXY": "",
                "no_proxy": "",
            }
            labels["sandboxd.network_name"] = network_name
            labels["sandboxd.bridge"] = bridge

        volumes = {workspace: {"bind": "/workspace", "mode": "rw"}}
        if not use_proxy:
            volumes[RESOLV_CONF] = {"bind": "/etc/resolv.conf", "mode": "ro"}
        kwargs: dict[str, Any] = dict(
            image=image,
            command=["sleep", "infinity"],
            name=f"sandboxd-{sid[:16]}",
            detach=True,
            runtime=RUNTIME,
            working_dir="/workspace",
            labels=labels,
            volumes=volumes,
            mem_limit=f"{memory_mb}m",
            memswap_limit=f"{memory_mb}m",
            nano_cpus=int(cpus * 1_000_000_000),
            pids_limit=PID_LIMIT,
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            tmpfs={"/tmp": "rw,size=256m"},
            environment={**body.env, **proxy_env},
            hostname=f"sbx-{sid[:8]}",
            init=True,
            auto_remove=False,
            restart_policy={"Name": "no"},
            ulimits=[Ulimit(name="nofile", soft=4096, hard=4096)],
        )
        if use_proxy:
            kwargs["network"] = rec["network_name"]
        elif body.network:
            kwargs["network"] = NETWORK
        else:
            kwargs["network_mode"] = "none"

        def _run():
            try:
                return client.containers.run(**kwargs)
            except ImageNotFound:
                raise HTTPException(
                    status_code=400, detail=f"image not available: {image}"
                ) from None
            except APIError as exc:
                raise HTTPException(
                    status_code=400 if use_proxy else 500,
                    detail=(
                        "failed to start sandbox under egress policy: "
                        f"{exc.explanation or exc}"
                        if use_proxy
                        else f"failed to start sandbox: {exc.explanation or exc}"
                    ),
                ) from exc

        container = await asyncio.to_thread(_run)
        container.reload()
        rec["container_id"] = container.id
        rec["status"] = container.status

        # all whitelisted images ship coreutils timeout; verify once
        has_timeout = True
        try:
            probe = container.exec_run(["sh", "-lc", "command -v timeout"], demux=True)
            has_timeout = probe.exit_code == 0
        except APIError:
            pass
        rec["has_timeout"] = has_timeout
    except HTTPException:
        if rec.get("container_id"):
            with suppress(Exception):
                await asyncio.to_thread(
                    client.containers.get(rec["container_id"]).remove, True
                )
        with suppress(Exception):
            await asyncio.to_thread(_cleanup_proxy_resources, rec)
        shutil.rmtree(workspace, ignore_errors=True)
        raise
    except Exception as exc:  # noqa: BLE001
        if rec.get("container_id"):
            with suppress(Exception):
                await asyncio.to_thread(
                    client.containers.get(rec["container_id"]).remove, True
                )
        with suppress(Exception):
            await asyncio.to_thread(_cleanup_proxy_resources, rec)
        shutil.rmtree(workspace, ignore_errors=True)
        if use_proxy:
            raise HTTPException(
                status_code=400,
                detail=f"egress policy could not be enforced: {exc}",
            ) from exc
        raise HTTPException(
            status_code=500, detail=f"failed to start sandbox: {exc}"
        ) from exc

    with _lock:
        _sandboxes[sid] = rec
    _persist()
    LOG.info(
        "created sandbox %s image=%s mem=%dmB ttl=%ds "
        "owner=%s egress=%s caller_sandbox_id=%s",
        sid,
        image,
        memory_mb,
        ttl,
        body.owner,
        egress_mode,
        caller_id or "",
    )
    return _public(rec)


def _public(rec: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": rec["id"],
        "image": rec["image"],
        "created_at": rec["created_at"],
        "expires_at": rec["expires_at"],
        "ttl_seconds": rec["ttl_seconds"],
        "network": rec["network"],
        "memory_mb": rec["memory_mb"],
        "cpus": rec["cpus"],
        "owner": rec.get("owner", ""),
        "status": rec.get("status", "unknown"),
        "workspace": "/workspace",
        "sandbox_id": rec.get("caller_sandbox_id", ""),
        "egress_mode": rec.get("egress_mode", "legacy"),
        "egress": rec.get("egress_policy"),
    }


@router.get("/v1/sandboxes")
async def list_sandboxes(
    owner: str | None = Query(None),
    sandbox_id: str | None = Query(None),
):
    with _lock:
        recs = list(_sandboxes.values())
    if owner is not None:
        recs = [r for r in recs if r.get("owner", "") == owner]
    if sandbox_id is not None:
        recs = [r for r in recs if r.get("caller_sandbox_id", "") == sandbox_id]
    for rec in recs:
        try:
            rec["status"] = client.containers.get(rec["container_id"]).status
        except NotFound:
            rec["status"] = "missing"
    return {
        "sandboxes": [_public(r) for r in recs],
        "count": len(recs),
        "limit": MAX_SANDBOXES,
    }


@router.get("/v1/sandboxes/{sid}")
async def inspect_sandbox(sid: str):
    rec = _get(sid)
    try:
        c = client.containers.get(rec["container_id"])
        rec["status"] = c.status
    except NotFound:
        rec["status"] = "missing"
    return _public(rec)


@router.delete("/v1/sandboxes/{sid}")
async def delete_sandbox(sid: str):
    await asyncio.to_thread(_remove, sid, "api request")
    return {"deleted": sid}


@router.post("/v1/sandboxes/{sid}/extend")
async def extend_sandbox(sid: str, body: ExtendRequest):
    rec = _get(sid)
    ttl = _clamp(body.ttl_seconds, 10, MAX_TTL)
    rec["ttl_seconds"] = ttl
    rec["expires_at"] = _now() + ttl
    _persist()
    return _public(rec)


@router.get("/v1/sandboxes/{sid}/logs")
async def sandbox_logs(sid: str, tail: int = Query(200, ge=1, le=5000)):
    rec = _get(sid)
    c = _container(rec)

    def _logs() -> str:
        return c.logs(stdout=True, stderr=True, tail=tail).decode("utf-8", "replace")

    text = await asyncio.to_thread(_logs)
    if len(text) > MAX_OUTPUT:
        text = text[-MAX_OUTPUT:]
    return {"logs": text}
