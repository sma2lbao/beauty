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
import fcntl
import hmac
import io
import json
import logging
import os
import posixpath
import shlex
import shutil
import socket as socketlib
import subprocess
import tarfile
import threading
import time
import uuid
from contextlib import asynccontextmanager, suppress
from typing import Any

import docker
import uvicorn
from docker.errors import APIError, DockerException, ImageNotFound, NotFound
from docker.types import IPAMConfig, IPAMPool, Ulimit
from fastapi import (
    FastAPI,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from lab_sandboxd import egress_proxy as egress


# --------------------------------------------------------------------------
# configuration
# --------------------------------------------------------------------------
def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def _bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


TOKEN = os.getenv("SANDBOXD_TOKEN", "").strip()
RUNTIME = os.getenv("SANDBOXD_RUNTIME", "runsc")
NETWORK = os.getenv("SANDBOXD_DOCKER_NETWORK", "sandboxd-net")
BRIDGE = os.getenv("SANDBOXD_BRIDGE", "br-sandboxd")
SUBNET = os.getenv("SANDBOXD_SUBNET", "172.30.0.0/16")
GATEWAY = os.getenv("SANDBOXD_GATEWAY", "172.30.0.1")
IMAGES = [
    x.strip()
    for x in os.getenv(
        "SANDBOXD_IMAGES", "python:3.11-slim,node:20-slim,ubuntu:24.04"
    ).split(",")
    if x.strip()
]
MAX_SANDBOXES = _int("SANDBOXD_MAX_SANDBOXES", 2)
DEFAULT_MEMORY_MB = _int("SANDBOXD_DEFAULT_MEMORY_MB", 384)
MAX_MEMORY_MB = _int("SANDBOXD_MAX_MEMORY_MB", 1024)
DEFAULT_CPUS = _float("SANDBOXD_DEFAULT_CPUS", 1.0)
MAX_CPUS = _float("SANDBOXD_MAX_CPUS", 2.0)
DEFAULT_TTL = _int("SANDBOXD_DEFAULT_TTL", 3600)
MAX_TTL = _int("SANDBOXD_MAX_TTL", 86400)
DEFAULT_EXEC_TIMEOUT = _int("SANDBOXD_EXEC_TIMEOUT", 60)
MAX_EXEC_TIMEOUT = _int("SANDBOXD_MAX_EXEC_TIMEOUT", 600)
MAX_OUTPUT = _int("SANDBOXD_MAX_OUTPUT_BYTES", 1024 * 1024)
MAX_UPLOAD = _int("SANDBOXD_MAX_UPLOAD_BYTES", 32 * 1024 * 1024)
WORKSPACE_ROOT = os.getenv("SANDBOXD_WORKSPACE_ROOT", "/var/lib/sandboxd/workspaces")
STATE_FILE = os.getenv("SANDBOXD_STATE_FILE", "/var/lib/sandboxd/state.json")
# gVisor cannot use Docker's embedded DNS resolver (127.0.0.11); mount a real
# resolv.conf into every sandbox instead.
RESOLV_CONF = os.getenv("SANDBOXD_RESOLV_CONF", "/var/lib/sandboxd/resolv.conf")
DEFAULT_RESOLV_CONF = """nameserver 183.60.83.19
nameserver 183.60.82.98
nameserver 223.5.5.5
options timeout:2 attempts:2 ndots:0
"""
MAX_CONCURRENT_EXECS = _int("SANDBOXD_MAX_CONCURRENT_EXECS", 4)
MAX_PTY_SESSIONS = _int("SANDBOXD_MAX_PTY_SESSIONS", 2)
PID_LIMIT = _int("SANDBOXD_PID_LIMIT", 512)
# extra destination CIDRs to block from sandboxes (e.g. the host's public IP)
EXTRA_BLOCK = [
    x.strip() for x in os.getenv("SANDBOXD_BLOCK_CIDRS", "").split(",") if x.strip()
]

# ---- egress policy / proxy ------------------------------------------------
EGRESS_PROXY_ENABLED = _bool("SANDBOXD_EGRESS_PROXY_ENABLED", False)
EGRESS_NETWORK = os.getenv("SANDBOXD_EGRESS_NETWORK", "sandboxd-egress")
EGRESS_BRIDGE = os.getenv("SANDBOXD_EGRESS_BRIDGE", "bre-egress")
EGRESS_SUBNET = os.getenv("SANDBOXD_EGRESS_SUBNET", "172.29.0.0/16")
EGRESS_GATEWAY = os.getenv("SANDBOXD_EGRESS_GATEWAY", "172.29.0.1")
PROXY_IMAGE = os.getenv("SANDBOXD_PROXY_IMAGE", "python:3.11-slim")
PROXY_PORT = _int("SANDBOXD_PROXY_PORT", 3128)
PROXY_SCRIPT = os.getenv(
    "SANDBOXD_PROXY_SCRIPT",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "egress_proxy.py"),
)
AUDIT_ROOT = os.getenv("SANDBOXD_AUDIT_ROOT", "/var/lib/sandboxd/audit")
EGRESS_CONNECT_TIMEOUT = _int("SANDBOXD_EGRESS_CONNECT_TIMEOUT", 5)
EGRESS_DNS_TIMEOUT = _int("SANDBOXD_EGRESS_DNS_TIMEOUT", 5)
EGRESS_RELAY_TIMEOUT = _int("SANDBOXD_EGRESS_RELAY_TIMEOUT", 300)
EGRESS_MAX_AUDIT_BYTES = _int("SANDBOXD_EGRESS_MAX_AUDIT_BYTES", 2 * 1024 * 1024)
EGRESS_EVENTS_MAX_LIMIT = _int("SANDBOXD_EGRESS_EVENTS_MAX_LIMIT", 500)

LOG = logging.getLogger("sandboxd")
logging.basicConfig(
    level=os.getenv("SANDBOXD_LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

if not TOKEN:
    raise SystemExit("SANDBOXD_TOKEN is required")

client = docker.from_env(timeout=180)

_lock = threading.RLock()
_sandboxes: dict[str, dict[str, Any]] = {}
_stop = threading.Event()
_exec_slots: asyncio.Semaphore | None = None
_pty_slots: asyncio.Semaphore | None = None


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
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


# --------------------------------------------------------------------------
# network isolation
# --------------------------------------------------------------------------
def _drop_dest_rules(iface: str) -> list[list[str]]:
    cidrs = [
        "10.0.0.0/8",  # host private network (includes the host itself)
        "172.16.0.0/12",  # bridge gateway + other docker networks
        "192.168.0.0/16",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",  # link-local / cloud metadata
        *EXTRA_BLOCK,
    ]
    return [["-i", iface, "-d", cidr, "-j", "DROP"] for cidr in cidrs]


def _forward_rules(iface: str) -> list[list[str]]:
    return [
        # sandbox <-> sandbox on the same bridge
        ["-i", iface, "-o", iface, "-j", "DROP"],
        *_drop_dest_rules(iface),
    ]


def _egress_bridges() -> list[str]:
    return [BRIDGE] + ([EGRESS_BRIDGE] if EGRESS_PROXY_ENABLED else [])


def _iptables(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["iptables", *args],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )


def _ipt_ensure(chain: str, rule: list[str], insert_pos: int = 1) -> bool:
    if _iptables(["-C", chain, *rule]).returncode == 0:
        return True
    result = _iptables(["-I", chain, str(insert_pos), *rule])
    if result.returncode != 0:
        LOG.warning(
            "failed to add iptables rule %s %s: %s", chain, rule, result.stderr.strip()
        )
        return False
    return True


def apply_netfilter() -> bool:
    if not shutil.which("iptables"):
        LOG.warning("iptables not found; egress isolation not applied")
        return False
    ok = True
    # Packets to the host's own addresses are routed to INPUT, not FORWARD,
    # so the same destination blocks must exist in both chains.
    for iface in _egress_bridges():
        chains = {
            "DOCKER-USER": _forward_rules(iface),
            "INPUT": _drop_dest_rules(iface),
        }
        for chain, rules in chains.items():
            for rule in rules:
                if not _ipt_ensure(chain, rule):
                    ok = False
    with _lock:
        records = list(_sandboxes.values())
    for rec in records:
        if rec.get("egress_mode") in ("public", "allowlist") and rec.get("proxy_ip"):
            try:
                _apply_sbx_netfilter(rec)
            except Exception as exc:  # noqa: BLE001
                ok = False
                LOG.warning(
                    "failed to reapply netfilter for %s: %s", rec.get("id"), exc
                )
    return ok


def ensure_network() -> None:
    try:
        client.networks.get(NETWORK)
        return
    except NotFound:
        pass
    ipam = IPAMConfig(pool_configs=[IPAMPool(subnet=SUBNET, gateway=GATEWAY)])
    client.networks.create(
        NETWORK,
        driver="bridge",
        ipam=ipam,
        options={"com.docker.network.bridge.name": BRIDGE},
        labels={"sandboxd.managed": "true"},
    )
    LOG.info("created docker network %s (%s, bridge %s)", NETWORK, SUBNET, BRIDGE)


def ensure_egress_network() -> None:
    if not EGRESS_PROXY_ENABLED:
        return
    try:
        client.networks.get(EGRESS_NETWORK)
        return
    except NotFound:
        pass
    ipam = IPAMConfig(
        pool_configs=[IPAMPool(subnet=EGRESS_SUBNET, gateway=EGRESS_GATEWAY)]
    )
    client.networks.create(
        EGRESS_NETWORK,
        driver="bridge",
        ipam=ipam,
        options={"com.docker.network.bridge.name": EGRESS_BRIDGE},
        labels={"sandboxd.managed": "true", "sandboxd.role": "egress-network"},
    )
    LOG.info(
        "created egress network %s (%s, bridge %s)",
        EGRESS_NETWORK,
        EGRESS_SUBNET,
        EGRESS_BRIDGE,
    )


# --------------------------------------------------------------------------
# per-sandbox isolation and proxy helpers
# --------------------------------------------------------------------------
def _sbx_chain_name(sid: str) -> str:
    return "SDX-" + sid[:8]


def _sbx_bridge_name(sid: str) -> str:
    return "brs" + sid[:10]


def _sbx_network_name(sid: str) -> str:
    return "sandboxd-sbx-" + sid[:12]


def _apply_sbx_netfilter(rec: dict[str, Any]) -> None:
    bridge = rec["bridge"]
    proxy_ip = rec["proxy_ip"]
    chain = rec["iptables_chain"]
    rules = [
        [
            "-i",
            bridge,
            "-m",
            "conntrack",
            "--ctstate",
            "ESTABLISHED,RELATED",
            "-j",
            "ACCEPT",
        ],
        [
            "-i",
            bridge,
            "-o",
            bridge,
            "-d",
            proxy_ip,
            "-p",
            "tcp",
            "--dport",
            str(PROXY_PORT),
            "-j",
            "ACCEPT",
        ],
        ["-i", bridge, "-j", "DROP"],
    ]
    chain_ok = False
    listing = _iptables(["-S", chain])
    if listing.returncode == 0:
        chain_lines = [
            line
            for line in listing.stdout.splitlines()
            if line.startswith(f"-A {chain} ")
        ]
        if len(chain_lines) == len(rules) and all(
            _iptables(["-C", chain, *rule]).returncode == 0 for rule in rules
        ):
            chain_ok = True
    if not chain_ok:
        if _iptables(["-L", chain]).returncode != 0:
            result = _iptables(["-N", chain])
            if result.returncode != 0:
                raise RuntimeError(
                    f"cannot create iptables chain {chain}: {result.stderr.strip()}"
                )
        result = _iptables(["-F", chain])
        if result.returncode != 0:
            raise RuntimeError(
                f"cannot flush iptables chain {chain}: {result.stderr.strip()}"
            )
        for rule in rules:
            result = _iptables(["-A", chain, *rule])
            if result.returncode != 0:
                raise RuntimeError(
                    f"cannot populate iptables chain {chain}: {result.stderr.strip()}"
                )
    for parent in ("FORWARD", "INPUT"):
        jump = ["-i", bridge, "-j", chain]
        if _iptables(["-C", parent, *jump]).returncode != 0:
            result = _iptables(["-I", parent, "1", *jump])
            if result.returncode != 0:
                raise RuntimeError(
                    f"cannot hook {chain} into {parent}: {result.stderr.strip()}"
                )


def _remove_sbx_netfilter(rec: dict[str, Any]) -> None:
    bridge = rec.get("bridge")
    chain = rec.get("iptables_chain")
    if not bridge or not chain or not shutil.which("iptables"):
        return
    for parent in ("FORWARD", "INPUT"):
        jump = ["-i", bridge, "-j", chain]
        for _ in range(8):
            if _iptables(["-C", parent, *jump]).returncode != 0:
                break
            if _iptables(["-D", parent, *jump]).returncode != 0:
                break
    _iptables(["-F", chain])
    _iptables(["-X", chain])


def ensure_resolv_conf() -> None:
    os.makedirs(os.path.dirname(RESOLV_CONF), exist_ok=True)
    if not os.path.exists(RESOLV_CONF):
        with open(RESOLV_CONF, "w", encoding="utf-8") as f:
            f.write(DEFAULT_RESOLV_CONF)
        LOG.info("wrote default resolv.conf to %s", RESOLV_CONF)


def _create_sbx_network(sid: str):
    name = _sbx_network_name(sid)
    bridge = _sbx_bridge_name(sid)
    net = client.networks.create(
        name,
        driver="bridge",
        internal=True,
        options={"com.docker.network.bridge.name": bridge},
        labels={
            "sandboxd.managed": "true",
            "sandboxd.role": "sandbox-network",
            "sandboxd.id": sid,
        },
    )
    return net, name, bridge


def _wait_tcp(host: str, port: int, timeout: float = 10.0) -> bool:
    deadline = time.time() + timeout
    last_error: BaseException | None = None
    while time.time() < deadline:
        try:
            with socketlib.create_connection((host, port), timeout=0.5):
                return True
        except OSError as exc:
            last_error = exc
            time.sleep(0.1)
    LOG.warning("proxy %s:%s not ready: %s", host, port, last_error)
    return False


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
    }
    proxy = client.containers.create(
        PROXY_IMAGE,
        command=["python", "/sandboxd/egress_proxy.py"],
        name=f"sandboxd-proxy-{sid[:16]}",
        labels={
            "sandboxd.managed": "true",
            "sandboxd.role": "egress-proxy",
            "sandboxd.id": sid,
            "sandboxd.caller_sandbox_id": caller_id or "",
        },
        environment=env,
        volumes={
            PROXY_SCRIPT: {"bind": "/sandboxd/egress_proxy.py", "mode": "ro"},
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


# --------------------------------------------------------------------------
# lifecycle
# --------------------------------------------------------------------------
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


def _validate_image(image: str) -> str:
    image = image.strip()
    if image not in IMAGES:
        raise HTTPException(
            status_code=400,
            detail=f"image not allowed; choose one of {IMAGES}",
        )
    return image


# --------------------------------------------------------------------------
# models
# --------------------------------------------------------------------------
class CreateSandbox(BaseModel):
    image: str | None = None
    network: bool = True
    memory_mb: int | None = None
    cpus: float | None = None
    ttl_seconds: int | None = None
    owner: str = Field(default="", max_length=128)
    env: dict[str, str] = Field(default_factory=dict)
    sandbox_id: str | None = None
    egress: dict[str, Any] | None = None


class ExecRequest(BaseModel):
    cmd: str | list[str]
    shell: bool | None = None
    cwd: str = "/workspace"
    env: dict[str, str] = Field(default_factory=dict)
    timeout_seconds: int | None = None
    detach: bool = False


class ExtendRequest(BaseModel):
    ttl_seconds: int


# --------------------------------------------------------------------------
# app
# --------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(_: FastAPI):
    global _exec_slots
    _exec_slots = asyncio.Semaphore(MAX_CONCURRENT_EXECS)
    global _pty_slots
    _pty_slots = asyncio.Semaphore(MAX_PTY_SESSIONS)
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
    _stop.set()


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
    with _lock:
        count = len(_sandboxes)
    return {
        "status": "ok" if docker_ok else "degraded",
        "docker": docker_ok,
        "runtime": RUNTIME,
        "sandboxes": count,
        "max_sandboxes": MAX_SANDBOXES,
        "egress_proxy_enabled": EGRESS_PROXY_ENABLED,
    }


# ---- sandbox lifecycle ---------------------------------------------------
@app.post("/v1/sandboxes", status_code=201)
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
                egress_policy = egress.normalize_create_policy(body.egress)
            except egress.PolicyError as exc:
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


@app.get("/v1/sandboxes")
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


@app.get("/v1/sandboxes/{sid}")
async def inspect_sandbox(sid: str):
    rec = _get(sid)
    try:
        c = client.containers.get(rec["container_id"])
        rec["status"] = c.status
    except NotFound:
        rec["status"] = "missing"
    return _public(rec)


@app.delete("/v1/sandboxes/{sid}")
async def delete_sandbox(sid: str):
    await asyncio.to_thread(_remove, sid, "api request")
    return {"deleted": sid}


@app.post("/v1/sandboxes/{sid}/extend")
async def extend_sandbox(sid: str, body: ExtendRequest):
    rec = _get(sid)
    ttl = _clamp(body.ttl_seconds, 10, MAX_TTL)
    rec["ttl_seconds"] = ttl
    rec["expires_at"] = _now() + ttl
    _persist()
    return _public(rec)


# ---- exec ----------------------------------------------------------------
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


@app.post("/v1/sandboxes/{sid}/exec")
async def exec_cmd(sid: str, req: ExecRequest):
    rec = _get(sid)
    assert _exec_slots is not None
    async with _exec_slots:
        return await asyncio.to_thread(_exec_sync, rec, req)


# ---- files ---------------------------------------------------------------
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


@app.put("/v1/sandboxes/{sid}/files")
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


@app.get("/v1/sandboxes/{sid}/files")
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


@app.get("/v1/sandboxes/{sid}/files/list")
async def list_files(sid: str, path: str = Query("")):
    rec = _get(sid)
    rel = _safe_rel(path)
    return await asyncio.to_thread(_list_sync, rec, rel)


@app.delete("/v1/sandboxes/{sid}/files")
async def delete_file(sid: str, path: str = Query(...)):
    rec = _get(sid)
    rel = _safe_rel(path)
    await asyncio.to_thread(_rm_sync, rec, rel)
    return {"deleted": path}


@app.get("/v1/sandboxes/{sid}/logs")
async def sandbox_logs(sid: str, tail: int = Query(200, ge=1, le=5000)):
    rec = _get(sid)
    c = _container(rec)

    def _logs() -> str:
        return c.logs(stdout=True, stderr=True, tail=tail).decode("utf-8", "replace")

    text = await asyncio.to_thread(_logs)
    if len(text) > MAX_OUTPUT:
        text = text[-MAX_OUTPUT:]
    return {"logs": text}


# ---- egress audit --------------------------------------------------------
@app.get("/v1/sandboxes/{sid}/egress-events")
async def egress_events(
    sid: str,
    since: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
):
    rec = _get(sid)
    limit = min(limit, EGRESS_EVENTS_MAX_LIMIT)
    events, next_cursor, has_more = await asyncio.to_thread(
        _read_audit_events, rec, since, limit
    )
    return {
        "sandbox_id": rec["id"],
        "caller_sandbox_id": rec.get("caller_sandbox_id", ""),
        "events": events,
        "next_cursor": next_cursor,
        "has_more": has_more,
    }


@app.delete("/v1/sandboxes/{sid}/egress-events")
async def cleanup_egress_events(sid: str, up_to: int = Query(..., ge=0)):
    rec = _get(sid)
    deleted = await asyncio.to_thread(_cleanup_audit_events, rec, up_to)
    return {"deleted": deleted, "cursor": up_to}


@app.get("/v1/sandboxes/{sid}/egress-stats")
async def egress_stats(sid: str):
    rec = _get(sid)
    stats = await asyncio.to_thread(_audit_stats, rec)
    return {
        "sandbox_id": rec["id"],
        "caller_sandbox_id": rec.get("caller_sandbox_id", ""),
        **stats,
    }


# ---- PTY / WebSocket terminal -------------------------------------------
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


@app.websocket("/v1/sandboxes/{sid}/pty")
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

    assert _pty_slots is not None
    try:
        await asyncio.wait_for(_pty_slots.acquire(), timeout=0.1)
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
        _pty_slots.release()


if __name__ == "__main__":
    uvicorn.run(
        app,
        host=os.getenv("SANDBOXD_BIND", "127.0.0.1"),
        port=_int("SANDBOXD_PORT", 8088),
        log_level=os.getenv("SANDBOXD_LOG_LEVEL", "info").lower(),
        access_log=True,
    )
