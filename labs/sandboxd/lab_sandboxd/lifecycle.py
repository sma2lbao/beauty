"""Sandbox discovery, removal and TTL reaper."""

from __future__ import annotations

import json
import os
import shutil

from docker.errors import APIError, NotFound
from fastapi import HTTPException

from lab_sandboxd.config import (
    AUDIT_ROOT,
    DEFAULT_CPUS,
    DEFAULT_MEMORY_MB,
    DEFAULT_TTL,
    LOG,
    STATE_FILE,
    WORKSPACE_ROOT,
)
from lab_sandboxd.docker_client import client
from lab_sandboxd.egress import _cleanup_proxy_resources
from lab_sandboxd.network import (
    _apply_sbx_netfilter,
    _sbx_bridge_name,
    _sbx_chain_name,
    _sbx_network_name,
    apply_netfilter,
)
from lab_sandboxd.state import _lock, _now, _persist, _sandboxes, _stop


def _discover() -> None:
    """Adopt containers left behind by a previous process."""
    with _lock:
        _sandboxes.clear()
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                saved = json.load(f)
        except (OSError, ValueError):
            saved = {}
    else:
        saved = {}

    for c in client.containers.list(
        all=True, filters={"label": "sandboxd.managed=true"}
    ):
        if c.labels.get("sandboxd.role") == "egress-proxy":
            continue
        sid = c.labels.get("sandboxd.id", "")
        if not sid:
            continue
        rec = saved.get(sid) or {}
        egress_mode = rec.get("egress_mode") or c.labels.get(
            "sandboxd.egress_mode", "legacy"
        )
        rec.update(
            {
                "id": sid,
                "container_id": c.id,
                "image": c.labels.get(
                    "sandboxd.image", c.image.tags[0] if c.image.tags else "?"
                ),
                "created_at": float(c.labels.get("sandboxd.created", _now())),
                "ttl_seconds": int(c.labels.get("sandboxd.ttl", DEFAULT_TTL)),
                "network": c.labels.get("sandboxd.network", "true") == "true",
                "memory_mb": int(c.labels.get("sandboxd.memory_mb", DEFAULT_MEMORY_MB)),
                "cpus": float(c.labels.get("sandboxd.cpus", DEFAULT_CPUS)),
                "owner": c.labels.get("sandboxd.owner", ""),
                "workspace": os.path.join(WORKSPACE_ROOT, sid),
                "has_timeout": rec.get("has_timeout", True),
                "egress_mode": egress_mode,
                "caller_sandbox_id": rec.get(
                    "caller_sandbox_id",
                    c.labels.get("sandboxd.caller_sandbox_id", ""),
                ),
                "network_name": rec.get("network_name")
                or c.labels.get("sandboxd.network_name")
                or (
                    _sbx_network_name(sid)
                    if egress_mode in ("public", "allowlist")
                    else None
                ),
                "bridge": rec.get("bridge")
                or c.labels.get("sandboxd.bridge")
                or (
                    _sbx_bridge_name(sid)
                    if egress_mode in ("public", "allowlist")
                    else None
                ),
            }
        )
        if egress_mode in ("public", "allowlist"):
            rec["iptables_chain"] = rec.get("iptables_chain") or _sbx_chain_name(sid)
            rec["audit_dir"] = rec.get("audit_dir") or os.path.join(AUDIT_ROOT, sid)
            os.makedirs(rec["audit_dir"], exist_ok=True)
            proxy_id = rec.get("proxy_id")
            if not proxy_id:
                try:
                    proxies = client.containers.list(
                        all=True,
                        filters={
                            "label": [
                                "sandboxd.role=egress-proxy",
                                f"sandboxd.id={sid}",
                            ]
                        },
                    )
                    if proxies:
                        proxy_id = proxies[0].id
                except APIError:
                    proxies = []
                rec["proxy_id"] = proxy_id
            if proxy_id:
                try:
                    proxy = client.containers.get(proxy_id)
                    if proxy.status != "running":
                        proxy.start()
                        proxy.reload()
                    proxy_ip = (
                        proxy.attrs.get("NetworkSettings", {})
                        .get("Networks", {})
                        .get(rec.get("network_name", ""), {})
                        .get("IPAddress", "")
                    )
                    if proxy_ip:
                        rec["proxy_ip"] = proxy_ip
                    if not rec.get("egress_policy"):
                        env_map = dict(
                            item.split("=", 1)
                            for item in (proxy.attrs.get("Config", {}).get("Env") or [])
                            if "=" in item
                        )
                        raw = env_map.get("EGRESS_POLICY")
                        if raw:
                            rec["egress_policy"] = json.loads(raw)
                except (NotFound, APIError, ValueError) as exc:
                    LOG.warning("proxy adoption failed for %s: %s", sid, exc)
            if rec.get("proxy_ip") and rec.get("bridge"):
                try:
                    _apply_sbx_netfilter(rec)
                except Exception as exc:  # noqa: BLE001
                    LOG.warning("netfilter restore failed for %s: %s", sid, exc)
        rec.setdefault("expires_at", rec["created_at"] + rec["ttl_seconds"])
        os.makedirs(rec["workspace"], exist_ok=True)
        if c.status != "running" and rec["expires_at"] > _now():
            try:
                c.start()
            except APIError as exc:
                LOG.warning("could not restart %s: %s", sid, exc)
        rec["status"] = c.status
        with _lock:
            _sandboxes[sid] = rec
    if _sandboxes:
        LOG.info("adopted %d existing sandbox(es)", len(_sandboxes))


def _remove(sid: str, reason: str = "request") -> None:
    with _lock:
        rec = _sandboxes.pop(sid, None)
    if not rec:
        raise HTTPException(status_code=404, detail="sandbox not found")
    try:
        client.containers.get(rec["container_id"]).remove(force=True)
    except NotFound:
        pass
    except APIError as exc:
        LOG.warning("container remove failed for %s: %s", sid, exc)
    _cleanup_proxy_resources(rec)
    shutil.rmtree(rec.get("workspace", ""), ignore_errors=True)
    _persist()
    LOG.info("removed sandbox %s (%s)", sid, reason)


def _reaper() -> None:
    last_netfilter = 0.0
    while not _stop.wait(15):
        now = _now()
        if now - last_netfilter > 60:
            apply_netfilter()
            last_netfilter = now
        with _lock:
            expired = [sid for sid, r in _sandboxes.items() if r["expires_at"] <= now]
        for sid in expired:
            try:
                _remove(sid, reason="ttl expired")
            except Exception as exc:  # noqa: BLE001
                LOG.warning("reaper failed for %s: %s", sid, exc)
