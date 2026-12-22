"""Per-sandbox egress proxy container management and audit helpers."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import time
from contextlib import suppress
from typing import Any

from docker.errors import APIError, NotFound

from lab_sandboxd.config import (
    EGRESS_CONNECT_TIMEOUT,
    EGRESS_DNS_TIMEOUT,
    EGRESS_MAX_AUDIT_BYTES,
    EGRESS_NETWORK,
    EGRESS_RELAY_TIMEOUT,
    EXTRA_BLOCK,
    LOG,
    PACKAGE_DIR,
    PROXY_IMAGE,
    PROXY_PORT,
    RESOLV_CONF,
)
from lab_sandboxd.docker_client import client
from lab_sandboxd.network import _remove_sbx_netfilter, _wait_tcp


def _create_egress_proxy(
    sid: str,
    policy: dict[str, Any],
    caller_id: str,
    audit_dir: str,
    network_name: str,
):
    env = {
        "PROXY_PORT": str(PROXY_PORT),
        "EGRESS_POLICY": json.dumps(policy, separators=(",", ":")),
        "EGRESS_BLOCKED_CIDRS": ",".join(EXTRA_BLOCK),
        "EGRESS_CONNECT_TIMEOUT": str(EGRESS_CONNECT_TIMEOUT),
        "EGRESS_DNS_TIMEOUT": str(EGRESS_DNS_TIMEOUT),
        "EGRESS_RELAY_TIMEOUT": str(EGRESS_RELAY_TIMEOUT),
        "EGRESS_MAX_AUDIT_BYTES": str(EGRESS_MAX_AUDIT_BYTES),
        "AUDIT_FILE": "/audit/events.jsonl",
        "SANDBOXD_INTERNAL_ID": sid,
        "SANDBOXD_CALLER_ID": caller_id or "",
        "PYTHONUNBUFFERED": "1",
        "PYTHONPATH": "/sandboxd",
    }
    proxy = client.containers.create(
        PROXY_IMAGE,
        command=["python", "-m", "lab_sandboxd.egress_proxy"],
        working_dir="/sandboxd",
        name=f"sandboxd-proxy-{sid[:16]}",
        labels={
            "sandboxd.managed": "true",
            "sandboxd.role": "egress-proxy",
            "sandboxd.id": sid,
            "sandboxd.caller_sandbox_id": caller_id or "",
        },
        environment=env,
        volumes={
            PACKAGE_DIR: {"bind": "/sandboxd/lab_sandboxd", "mode": "ro"},
            RESOLV_CONF: {"bind": "/etc/resolv.conf", "mode": "ro"},
            audit_dir: {"bind": "/audit", "mode": "rw"},
        },
        mem_limit="128m",
        memswap_limit="128m",
        nano_cpus=500_000_000,
        pids_limit=128,
        cap_drop=["ALL"],
        security_opt=["no-new-privileges:true"],
        tmpfs={"/tmp": "rw,size=32m"},
        network=EGRESS_NETWORK,
        hostname=f"egress-{sid[:8]}",
        init=True,
        auto_remove=False,
        restart_policy={"Name": "unless-stopped"},
    )
    try:
        proxy.start()
        internal_net = client.networks.get(network_name)
        internal_net.connect(proxy)
        proxy.reload()
        nets = proxy.attrs.get("NetworkSettings", {}).get("Networks", {})
        proxy_ip = nets.get(network_name, {}).get("IPAddress", "")
        if not proxy_ip:
            raise RuntimeError("egress proxy has no IP on sandbox network")
        if not _wait_tcp(proxy_ip, PROXY_PORT, timeout=10.0):
            raise RuntimeError("egress proxy did not become ready")
    except Exception:
        with suppress(Exception):
            proxy.remove(force=True)
        raise
    return proxy, proxy_ip


def _cleanup_proxy_resources(rec: dict[str, Any]) -> None:
    sid = rec.get("id", "")
    proxy_id = rec.get("proxy_id")
    if proxy_id:
        try:
            client.containers.get(proxy_id).remove(force=True)
        except NotFound:
            pass
        except APIError as exc:
            LOG.warning("proxy remove failed for %s: %s", sid, exc)
    if sid:
        try:
            for proxy in client.containers.list(
                all=True,
                filters={"label": ["sandboxd.role=egress-proxy", f"sandboxd.id={sid}"]},
            ):
                with suppress(APIError):
                    proxy.remove(force=True)
        except APIError:
            pass
    try:
        _remove_sbx_netfilter(rec)
    except Exception as exc:  # noqa: BLE001
        LOG.warning("netfilter cleanup failed for %s: %s", sid, exc)
    network_name = rec.get("network_name")
    if network_name:
        for _ in range(3):
            try:
                client.networks.get(network_name).remove()
                break
            except NotFound:
                break
            except APIError as exc:
                LOG.warning("network remove failed for %s: %s", network_name, exc)
                time.sleep(0.2)
    audit_dir = rec.get("audit_dir")
    if audit_dir:
        shutil.rmtree(audit_dir, ignore_errors=True)


def _ensure_proxy_running(rec: dict[str, Any]) -> bool:
    proxy_id = rec.get("proxy_id")
    if not proxy_id:
        return False
    try:
        proxy = client.containers.get(proxy_id)
    except NotFound:
        return False
    if proxy.status != "running":
        try:
            proxy.start()
            proxy.reload()
        except APIError as exc:
            LOG.warning("could not restart proxy for %s: %s", rec.get("id"), exc)
            return False
    return True


def _audit_events_path(rec: dict[str, Any]) -> str | None:
    audit_dir = rec.get("audit_dir")
    return os.path.join(audit_dir, "events.jsonl") if audit_dir else None


def _read_audit_events(rec: dict[str, Any], since: int, limit: int):
    path = _audit_events_path(rec)
    if not path or not os.path.exists(path):
        return [], since, False
    lock_path = path + ".lock"
    try:
        with open(lock_path, "a+", encoding="utf-8") as lf:
            fcntl.flock(lf, fcntl.LOCK_SH)
            try:
                with open(path, encoding="utf-8") as f:
                    lines = f.readlines()
            finally:
                fcntl.flock(lf, fcntl.LOCK_UN)
    except OSError:
        return [], since, False
    events = []
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if (
            isinstance(event, dict)
            and isinstance(event.get("seq"), int)
            and event["seq"] > since
        ):
            events.append(event)
    events.sort(key=lambda e: e.get("seq", 0))
    page = events[:limit]
    next_cursor = page[-1]["seq"] if page else since
    return page, next_cursor, len(events) > limit


def _cleanup_audit_events(rec: dict[str, Any], up_to: int) -> int:
    path = _audit_events_path(rec)
    if not path or not os.path.exists(path):
        return 0
    lock_path = path + ".lock"
    try:
        with open(lock_path, "a+", encoding="utf-8") as lf:
            fcntl.flock(lf, fcntl.LOCK_EX)
            try:
                with open(path, encoding="utf-8") as f:
                    lines = f.readlines()
                keep = []
                deleted = 0
                for line in lines:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        deleted += 1
                        continue
                    if (
                        isinstance(event, dict)
                        and isinstance(event.get("seq"), int)
                        and event["seq"] > up_to
                    ):
                        keep.append(line)
                    else:
                        deleted += 1
                tmp = path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.writelines(keep)
                os.replace(tmp, path)
                return deleted
            finally:
                fcntl.flock(lf, fcntl.LOCK_UN)
    except OSError:
        return 0


def _audit_stats(rec: dict[str, Any]) -> dict[str, Any]:
    path = _audit_events_path(rec)
    stats: dict[str, Any] = {
        "total": 0,
        "allow": 0,
        "deny": 0,
        "bytes_in": 0,
        "bytes_out": 0,
        "by_host": {},
        "by_reason": {},
    }
    if not path or not os.path.exists(path):
        return stats
    try:
        with open(path + ".lock", "a+", encoding="utf-8") as lf:
            fcntl.flock(lf, fcntl.LOCK_SH)
            try:
                with open(path, encoding="utf-8") as f:
                    lines = f.readlines()
            finally:
                fcntl.flock(lf, fcntl.LOCK_UN)
    except OSError:
        return stats
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        stats["total"] += 1
        decision = event.get("decision", "deny")
        if decision == "allow":
            stats["allow"] += 1
        else:
            stats["deny"] += 1
        stats["bytes_in"] += int(event.get("bytes_in", 0) or 0)
        stats["bytes_out"] += int(event.get("bytes_out", 0) or 0)
        host = event.get("host") or ""
        host_stats = stats["by_host"].setdefault(host, {"allow": 0, "deny": 0})
        host_stats["allow" if decision == "allow" else "deny"] += 1
        reason = event.get("reason") or ""
        stats["by_reason"][reason] = stats["by_reason"].get(reason, 0) + 1
    return stats
