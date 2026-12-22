"""Environment configuration for sandboxd."""

from __future__ import annotations

import logging
import os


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

PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
