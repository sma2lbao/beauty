"""End-to-end cleanup and regression tests against a running sandboxd."""

from __future__ import annotations

import os
import subprocess
import time

import pytest
from docker.errors import NotFound

from tests.e2e_helpers import (
    BASE,
    TOKEN,
    ApiError,
    _docker,
    run_tool,
)

AUDIT_ROOT = os.environ.get("SANDBOXD_AUDIT_ROOT", "/var/lib/sandboxd/audit")


def audit_dir(sid: str) -> str:
    return os.path.join(AUDIT_ROOT, sid)


# --------------------------------------------------------------------------
def test_ttl_expiry_cleans_resources(api, make_sandbox):
    dc = _docker()
    sb = make_sandbox(
        {
            "network": False,
            "ttl_seconds": 10,
            "egress": {
                "mode": "allowlist",
                "rules": [{"host": "example.com", "decision": "allow"}],
            },
        }
    )
    sid = sb["id"]
    labels = {"label": [f"sandboxd.id={sid}", "sandboxd.role=egress-proxy"]}
    assert len(dc.containers.list(all=True, filters=labels)) == 1
    deadline = time.time() + 45
    gone = False
    while time.time() < deadline:
        try:
            api.call("GET", f"/v1/sandboxes/{sid}")
            time.sleep(1)
        except ApiError as exc:
            if exc.status == 404:
                gone = True
                break
            raise
    assert gone, "sandbox did not expire"
    # The reaper removes the in-memory mapping before deleting the remaining
    # resources; allow a short grace period for completion.
    cleanup_deadline = time.time() + 5
    while time.time() < cleanup_deadline:
        no_proxy = dc.containers.list(all=True, filters=labels) == []
        no_audit = not os.path.isdir(audit_dir(sid))
        no_chain = (
            subprocess.run(
                ["iptables", "-S", f"SDX-{sid[:8]}"], capture_output=True
            ).returncode
            != 0
        )
        if no_proxy and no_audit and no_chain:
            break
        time.sleep(0.1)
    assert dc.containers.list(all=True, filters=labels) == []
    with pytest.raises(NotFound):
        dc.networks.get(f"sandboxd-sbx-{sid[:12]}")
    assert not os.path.isdir(audit_dir(sid))
    assert (
        subprocess.run(
            ["iptables", "-S", f"SDX-{sid[:8]}"], capture_output=True
        ).returncode
        != 0
    )


# --------------------------------------------------------------------------


def test_delete_cleans_all_resources(api, make_sandbox):
    dc = _docker()
    sb = make_sandbox(
        {
            "network": False,
            "egress": {
                "mode": "allowlist",
                "rules": [{"host": "example.com", "decision": "allow"}],
            },
        }
    )
    sid = sb["id"]
    labels = {"label": [f"sandboxd.id={sid}", "sandboxd.role=egress-proxy"]}
    proxies = dc.containers.list(all=True, filters=labels)
    assert len(proxies) == 1
    net_name = f"sandboxd-sbx-{sid[:12]}"
    chain = f"SDX-{sid[:8]}"
    assert dc.networks.get(net_name)
    assert os.path.isdir(audit_dir(sid))
    assert (
        subprocess.run(["iptables", "-S", chain], capture_output=True).returncode == 0
    )

    api.delete(sid)
    assert dc.containers.list(all=True, filters=labels) == []
    with pytest.raises(NotFound):
        dc.networks.get(net_name)
    assert not os.path.isdir(audit_dir(sid))
    assert (
        subprocess.run(["iptables", "-S", chain], capture_output=True).returncode != 0
    )


# --------------------------------------------------------------------------
# proxy stopped -> fail closed
# --------------------------------------------------------------------------
def test_proxy_stopped_fails_closed(api, make_sandbox):
    dc = _docker()
    sb = make_sandbox(
        {
            "network": False,
            "egress": {
                "mode": "allowlist",
                "rules": [{"host": "example.com", "decision": "allow"}],
            },
        }
    )
    sid = sb["id"]
    proxies = dc.containers.list(
        all=True,
        filters={"label": [f"sandboxd.id={sid}", "sandboxd.role=egress-proxy"]},
    )
    assert len(proxies) == 1
    proxies[0].stop(timeout=2)
    out = run_tool(api, sid, "proxy_connect", "example.com", 443, 3)
    assert "ERROR" in out or "403" not in out
    # destroying a sandbox whose proxy is down must still clean everything
    api.delete(sid)
    assert (
        dc.containers.list(
            all=True,
            filters={"label": [f"sandboxd.id={sid}", "sandboxd.role=egress-proxy"]},
        )
        == []
    )


# --------------------------------------------------------------------------
# validation errors are 4xx and create nothing
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "payload",
    [
        {
            "network": True,
            "egress": {
                "mode": "allowlist",
                "rules": [{"host": "example.com", "decision": "allow"}],
            },
        },
        {
            "network": False,
            "egress": {
                "mode": "public",
                "rules": [{"host": "example.com", "decision": "allow"}],
            },
        },
        {
            "network": False,
            "egress": {
                "mode": "allowlist",
                "default": "allow",
                "rules": [{"host": "example.com", "decision": "allow"}],
            },
        },
        {"network": False, "egress": {"mode": "allowlist", "rules": []}},
        {
            "network": False,
            "egress": {
                "mode": "allowlist",
                "rules": [{"host": "example.com", "decision": "deny"}],
            },
        },
        {
            "network": False,
            "egress": {
                "mode": "allowlist",
                "rules": [{"host": "1.2.3.4", "decision": "allow"}],
            },
        },
        {
            "network": False,
            "egress": {
                "mode": "allowlist",
                "rules": [{"host": "localhost", "decision": "allow"}],
            },
        },
        {
            "network": False,
            "egress": {
                "mode": "allowlist",
                "rules": [{"host": "foo.local", "decision": "allow"}],
            },
        },
        {
            "network": False,
            "egress": {
                "mode": "allowlist",
                "rules": [{"host": "example.com:443", "decision": "allow"}],
            },
        },
        {
            "network": False,
            "egress": {
                "mode": "allowlist",
                "rules": [{"host": "http://example.com", "decision": "allow"}],
            },
        },
        {
            "network": False,
            "egress": {
                "mode": "allowlist",
                "rules": [{"host": "example.com", "ports": [0], "decision": "allow"}],
            },
        },
        {
            "network": False,
            "egress": {
                "mode": "allowlist",
                "rules": [
                    {"host": "example.com", "ports": [70000], "decision": "allow"}
                ],
            },
        },
        {
            "network": False,
            "egress": {
                "mode": "allowlist",
                "rules": [{"host": "example.com", "decision": "maybe"}],
            },
        },
        {
            "network": False,
            "sandbox_id": "x" * 33,
            "egress": {
                "mode": "allowlist",
                "rules": [{"host": "example.com", "decision": "allow"}],
            },
        },
        {
            "network": False,
            "egress": {
                "mode": "allowlist",
                "rules": [{"host": "example.com", "decision": "allow"}],
                "extra": 1,
            },
        },
        {
            "network": False,
            "egress": {
                "mode": "allowlist",
                "rules": [{"host": "*.*.example.com", "decision": "allow"}],
            },
        },
    ],
)
def test_invalid_egress_returns_4xx_and_creates_nothing(api, payload):
    before = api.list()["count"]
    with pytest.raises(ApiError) as exc:
        api.create(payload)
    assert 400 <= exc.value.status < 500
    assert api.list()["count"] == before


# --------------------------------------------------------------------------
# existing API regression on new and legacy-style requests
# --------------------------------------------------------------------------
def test_existing_api_regression_and_pty(api, make_sandbox):
    sb = make_sandbox(
        {"network": False, "owner": "e2e-regression-owner", "sandbox_id": "caller-reg"}
    )
    sid = sb["id"]
    assert api.list(owner="e2e-regression-owner")["sandboxes"][0]["id"] == sid

    assert "hello" in api.exec(sid, "echo hello")["stdout"]
    api.upload(sid, "dir/hello.txt", b"file-content\n")
    assert api.download(sid, "dir/hello.txt") == b"file-content\n"
    assert any(e["name"] == "hello.txt" for e in api.list_files(sid, "dir")["entries"])
    assert api.extend(sid, 600)["ttl_seconds"] == 600

    # WebSocket PTY regression
    websockets = pytest.importorskip("websockets")
    import asyncio

    async def _pty():
        ws_base = BASE.replace("https://", "wss://").replace("http://", "ws://")
        url = f"{ws_base}/v1/sandboxes/{sid}/pty"
        headers = {"Authorization": f"Bearer {TOKEN}"}
        async with websockets.connect(url, additional_headers=headers) as ws:
            await ws.send("echo PTY_OK_42\n")
            buf = b""
            while b"PTY_OK_42" not in buf:
                msg = await asyncio.wait_for(ws.recv(), 8)
                buf += msg if isinstance(msg, bytes) else msg.encode()
        return True

    assert asyncio.run(_pty())

    # legacy-style network=true (no egress) -> public via proxy when feature enabled
    pub = make_sandbox({"network": True})
    assert pub["egress_mode"] == "public"
    assert "STATUS 200" in run_tool(api, pub["id"], "fetch", "https://example.com")
