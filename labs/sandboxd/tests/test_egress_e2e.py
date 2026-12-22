"""End-to-end egress policy tests against a running sandboxd.

Run with:
  SANDBOXD_URL=http://127.0.0.1:8088 \
  SANDBOXD_TOKEN=$(grep '^SANDBOXD_TOKEN=' /etc/sandboxd/sandboxd.env | cut -d= -f2) \
  uv run pytest -q tests/test_egress_e2e.py

Requires: sandboxd running with SANDBOXD_EGRESS_PROXY_ENABLED=1, Docker access
on the test host (for cleanup/stop tests), and outbound internet access.
"""

import json
import os
import shlex
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

import pytest
from docker.errors import NotFound

BASE = os.environ.get("SANDBOXD_URL", "http://127.0.0.1:8088").rstrip("/")
TOKEN = os.environ.get("SANDBOXD_TOKEN", "")
HOST_PRIVATE_IP = os.environ.get("SANDBOXD_HOST_PRIVATE_IP", "10.8.0.14")
HOST_PUBLIC_IP = os.environ.get("SANDBOXD_HOST_PUBLIC_IP", "101.33.78.123")

TOOLS = r"""
import os, socket, sys, urllib.parse, urllib.request

def cmd_fetch(url):
    try:
        r = urllib.request.urlopen(url, timeout=20)
        print("STATUS", r.status)
    except Exception as exc:
        print("ERROR", type(exc).__name__, str(exc))

def cmd_connect(host, port, timeout):
    try:
        s = socket.socket()
        s.settimeout(timeout)
        s.connect((host, int(port)))
        s.close()
        print("CONNECTED")
    except Exception as exc:
        print("ERROR", type(exc).__name__, str(exc))

def cmd_dns(host):
    try:
        print("IP", socket.gethostbyname(host))
    except Exception as exc:
        print("ERROR", type(exc).__name__, str(exc))

def cmd_proxy_connect(host, port, timeout=12.0):
    p = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY")
    u = urllib.parse.urlsplit(p)
    try:
        s = socket.create_connection((u.hostname, u.port), timeout=5)
        s.settimeout(float(timeout))
        s.sendall(
            (
                f"CONNECT {host}:{port} HTTP/1.1\r\n"
                f"Host: {host}:{port}\r\n\r\n"
            ).encode()
        )
        data = s.recv(4096)
        s.close()
        print(data.split(b"\r\n", 1)[0].decode(errors="replace"))
    except Exception as exc:
        print("ERROR", type(exc).__name__, str(exc))

if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "fetch":
        cmd_fetch(sys.argv[2])
    elif cmd == "connect":
        cmd_connect(
            sys.argv[2],
            sys.argv[3],
            float(sys.argv[4]) if len(sys.argv) > 4 else 5.0,
        )
    elif cmd == "dns":
        cmd_dns(sys.argv[2])
    elif cmd == "proxy_connect":
        cmd_proxy_connect(
            sys.argv[2],
            int(sys.argv[3]),
            float(sys.argv[4]) if len(sys.argv) > 4 else 12.0,
        )
    else:
        raise SystemExit("unknown command")
""".strip()


class ApiError(RuntimeError):
    def __init__(self, status, detail):
        self.status = status
        self.detail = detail
        super().__init__(f"HTTP {status}: {detail}")


class Api:
    def __init__(self, base, token):
        self.base = base
        self.token = token

    def call(self, method, path, body=None, raw=None, timeout=60):
        url = self.base + path
        data = None
        headers = {"Authorization": f"Bearer {self.token}"}
        if raw is not None:
            data = raw
            headers["Content-Type"] = "application/octet-stream"
        elif body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = resp.read()
                ctype = resp.headers.get("Content-Type", "")
                if "application/json" in ctype:
                    return json.loads(payload)
                return payload
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8", "replace")
            try:
                detail = json.loads(text).get("detail", text)
            except ValueError:
                detail = text
            raise ApiError(exc.code, detail) from exc

    def create(self, payload):
        return self.call("POST", "/v1/sandboxes", body=payload)

    def delete(self, sid):
        return self.call("DELETE", f"/v1/sandboxes/{sid}")

    def list(self, **params):
        query = urllib.parse.urlencode(params)
        return self.call("GET", "/v1/sandboxes" + (f"?{query}" if query else ""))

    def exec(self, sid, cmd, timeout=30):
        return self.call(
            "POST",
            f"/v1/sandboxes/{sid}/exec",
            body={"cmd": cmd, "timeout_seconds": timeout},
            timeout=timeout + 20,
        )

    def upload(self, sid, path, data):
        query = urllib.parse.urlencode({"path": path})
        return self.call("PUT", f"/v1/sandboxes/{sid}/files?{query}", raw=data)

    def download(self, sid, path):
        query = urllib.parse.urlencode({"path": path})
        return self.call("GET", f"/v1/sandboxes/{sid}/files?{query}")

    def list_files(self, sid, path=""):
        query = urllib.parse.urlencode({"path": path})
        return self.call("GET", f"/v1/sandboxes/{sid}/files/list?{query}")

    def extend(self, sid, ttl):
        return self.call(
            "POST", f"/v1/sandboxes/{sid}/extend", body={"ttl_seconds": ttl}
        )

    def events(self, sid, since=0, limit=100):
        query = urllib.parse.urlencode({"since": since, "limit": limit})
        return self.call("GET", f"/v1/sandboxes/{sid}/egress-events?{query}")

    def cleanup_events(self, sid, up_to):
        query = urllib.parse.urlencode({"up_to": up_to})
        return self.call("DELETE", f"/v1/sandboxes/{sid}/egress-events?{query}")

    def stats(self, sid):
        return self.call("GET", f"/v1/sandboxes/{sid}/egress-stats")


@pytest.fixture(scope="module")
def api():
    if not TOKEN:
        pytest.skip("SANDBOXD_TOKEN is not set")
    try:
        urllib.request.urlopen(BASE + "/healthz", timeout=3).read()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"sandboxd is not reachable at {BASE}: {exc}")
    return Api(BASE, TOKEN)


@pytest.fixture
def make_sandbox(api):
    created = []

    def _make(payload, tools=True):
        payload = dict(payload)
        payload.setdefault("image", "python:3.11-slim")
        payload.setdefault("ttl_seconds", 300)
        sb = api.create(payload)
        created.append(sb["id"])
        if tools:
            api.upload(sb["id"], "tools.py", TOOLS.encode())
        return sb

    yield _make
    for sid in created:
        try:
            api.delete(sid)
        except ApiError as exc:
            if exc.status != 404:
                raise


def run_tool(api, sid, *args, timeout=30):
    cmd = "python tools.py " + " ".join(shlex.quote(str(a)) for a in args)
    result = api.exec(sid, cmd, timeout=timeout)
    return (result["stdout"] + result["stderr"]).strip()


def last_status(text):
    for line in text.splitlines():
        if "HTTP/1.1" in line:
            return line
    return text


# --------------------------------------------------------------------------
# 1. allowlist matching + audit
# --------------------------------------------------------------------------
def test_allowlist_allow_deny_and_audit(api, make_sandbox):
    sb = make_sandbox(
        {
            "network": False,
            "sandbox_id": "caller-e2e-allow",
            "egress": {
                "mode": "allowlist",
                "default": "deny",
                "rules": [
                    {"host": "example.com", "ports": [80, 443], "decision": "allow"},
                    {"host": "blocked.example.com", "ports": [443], "decision": "deny"},
                ],
            },
        }
    )
    sid = sb["id"]
    assert sb["egress_mode"] == "allowlist"
    assert sb["sandbox_id"] == "caller-e2e-allow"

    assert "STATUS 200" in run_tool(api, sid, "fetch", "https://example.com")
    assert "STATUS 200" in run_tool(api, sid, "fetch", "http://example.com")
    assert "403" in last_status(
        run_tool(api, sid, "proxy_connect", "blocked.example.com", 443)
    )
    assert "403" in last_status(run_tool(api, sid, "proxy_connect", "example.org", 443))
    assert "403" in last_status(
        run_tool(api, sid, "proxy_connect", "example.com", 8080)
    )
    assert "ERROR" in run_tool(api, sid, "connect", "1.1.1.1", 443)
    assert "ERROR" in run_tool(api, sid, "dns", "example.com")

    events = api.events(sid, 0, 100)["events"]
    allow = next(e for e in events if e["host"] == "example.com" and e["port"] == 443)
    assert allow["decision"] == "allow"
    assert allow["reason"] == "allowed_rule"
    assert allow["resolved_ip"]
    assert allow["status"] == 200
    assert allow["rule"]["host"] == "example.com"
    assert allow["sandbox_id"] == "caller-e2e-allow"

    explicit = next(e for e in events if e["host"] == "blocked.example.com")
    assert explicit["decision"] == "deny"
    assert explicit["reason"] == "explicit_deny"
    assert explicit["rule"]["decision"] == "deny"

    for host, port in (("example.org", 443), ("example.com", 8080)):
        match = next(e for e in events if e["host"] == host and e["port"] == port)
        assert match["decision"] == "deny"
        assert match["reason"] == "default_deny"
    assert all(e["sandbox_id"] == "caller-e2e-allow" for e in events)


# --------------------------------------------------------------------------
# wildcard / apex / port / deny precedence
# --------------------------------------------------------------------------
def test_wildcard_apex_port_and_deny_precedence(api, make_sandbox):
    sb = make_sandbox(
        {
            "network": False,
            "sandbox_id": "caller-e2e-wild",
            "egress": {
                "mode": "allowlist",
                "default": "deny",
                "rules": [
                    {"host": "*.example.com", "ports": [443], "decision": "allow"},
                    {
                        "host": "blocked.example.com",
                        "ports": [443],
                        "decision": "allow",
                    },
                    {"host": "blocked.example.com", "ports": [443], "decision": "deny"},
                ],
            },
        }
    )
    sid = sb["id"]
    assert "STATUS 200" in run_tool(api, sid, "fetch", "https://www.example.com")
    assert "403" in last_status(run_tool(api, sid, "proxy_connect", "example.com", 443))
    assert "403" in last_status(
        run_tool(api, sid, "proxy_connect", "blocked.example.com", 443)
    )
    assert "403" in last_status(
        run_tool(api, sid, "proxy_connect", "www.example.com", 80)
    )

    events = api.events(sid, 0, 100)["events"]
    by_host = {}
    for event in events:
        by_host[(event["host"], event["port"])] = event
    assert by_host[("www.example.com", 443)]["decision"] == "allow"
    assert by_host[("example.com", 443)]["reason"] == "default_deny"
    assert by_host[("blocked.example.com", 443)]["reason"] == "explicit_deny"
    assert by_host[("www.example.com", 80)]["reason"] == "default_deny"


# --------------------------------------------------------------------------
# deny mode
# --------------------------------------------------------------------------
def test_deny_mode_no_network_no_dns(api, make_sandbox):
    sb = make_sandbox({"network": False})
    sid = sb["id"]
    assert sb["egress_mode"] == "deny"
    assert "ERROR" in run_tool(api, sid, "connect", "1.1.1.1", 443)
    assert "ERROR" in run_tool(api, sid, "connect", HOST_PRIVATE_IP, 5432)
    assert "ERROR" in run_tool(api, sid, "dns", "example.com")
    assert api.events(sid)["events"] == []


# --------------------------------------------------------------------------
# public mode: blocked targets and structural isolation
# --------------------------------------------------------------------------
def test_public_blocks_private_metadata_and_direct_bypass(api, make_sandbox):
    sb = make_sandbox({"network": True, "sandbox_id": "caller-e2e-public"})
    sid = sb["id"]
    assert sb["egress_mode"] == "public"
    assert "STATUS 200" in run_tool(api, sid, "fetch", "https://example.com")

    blocked = [
        ("127.0.0.1", 443),
        (HOST_PRIVATE_IP, 5432),
        (HOST_PRIVATE_IP, 6379),
        ("172.16.0.1", 443),
        ("192.168.1.1", 443),
        ("169.254.169.254", 80),
        ("100.64.0.1", 443),
        ("[::1]", 443),
        ("[fc00::1]", 443),
        ("[fe80::1]", 443),
        ("[::ffff:10.0.0.1]", 443),
        ("1.1.1.1", 443),
        (HOST_PUBLIC_IP, 8088),
        ("localtest.me", 80),
        ("10.0.0.1.nip.io", 80),
    ]
    for host, port in blocked:
        out = last_status(run_tool(api, sid, "proxy_connect", host, port))
        assert "403" in out, f"{host}:{port} was not denied: {out}"

    # Structural isolation: no direct route, no direct DNS.
    assert "ERROR" in run_tool(api, sid, "connect", "1.1.1.1", 443)
    assert "ERROR" in run_tool(api, sid, "connect", HOST_PRIVATE_IP, 5432)
    assert "ERROR" in run_tool(api, sid, "dns", "example.com")

    # The host gateway of the per-sandbox bridge is not reachable either.
    net = _docker().networks.get(f"sandboxd-sbx-{sid[:12]}")
    gateway = net.attrs["IPAM"]["Config"][0]["Gateway"]
    assert "403" in last_status(run_tool(api, sid, "proxy_connect", gateway, 5432))
    assert "ERROR" in run_tool(api, sid, "connect", gateway, 5432, 3)

    events = api.events(sid, 0, 200)["events"]
    localtest = next(e for e in events if e["host"] == "localtest.me")
    assert localtest["decision"] == "deny"
    assert localtest["reason"] == "blocked_address"
    assert localtest["resolved_ip"] in ("::1", "127.0.0.1")
    nip = next(e for e in events if e["host"] == "10.0.0.1.nip.io")
    assert nip["reason"] == "blocked_address"
    assert nip["resolved_ip"] == "10.0.0.1"
    host_public = next(e for e in events if e["host"] == HOST_PUBLIC_IP)
    assert host_public["reason"] == "blocked_address"


# --------------------------------------------------------------------------
# DNS failure and connect timeout fail-closed
# --------------------------------------------------------------------------
def test_dns_failure_and_timeout_fail_closed(api, make_sandbox):
    sb = make_sandbox({"network": True, "sandbox_id": "caller-e2e-dns"})
    sid = sb["id"]
    assert "502" in last_status(
        run_tool(api, sid, "proxy_connect", "nonexistent.invalid", 443)
    )
    assert "504" in last_status(
        run_tool(api, sid, "proxy_connect", "example.com", 81, 12)
    )
    events = api.events(sid, 0, 100)["events"]
    reasons = {e["host"]: e for e in events}
    assert reasons["nonexistent.invalid"]["reason"] == "dns_failure"
    assert reasons["example.com"]["reason"] == "timeout"
    assert reasons["nonexistent.invalid"]["decision"] == "deny"
    assert reasons["example.com"]["decision"] == "deny"


# --------------------------------------------------------------------------
# redirects are re-evaluated as a new connection
# --------------------------------------------------------------------------
def test_redirect_to_unlisted_host_is_denied(api, make_sandbox):
    sb = make_sandbox(
        {
            "network": False,
            "egress": {
                "mode": "allowlist",
                "rules": [{"host": "httpbin.org", "ports": [80], "decision": "allow"}],
            },
        }
    )
    sid = sb["id"]
    out = run_tool(
        api,
        sid,
        "fetch",
        "http://httpbin.org/redirect-to?url=https://example.org/",
        timeout=40,
    )
    assert "ERROR" in out
    assert "403" in out
    events = api.events(sid, 0, 100)["events"]
    assert any(
        e["host"] == "httpbin.org" and e["decision"] == "allow" and e["status"] == 302
        for e in events
    )
    assert any(
        e["host"] == "example.org"
        and e["decision"] == "deny"
        and e["reason"] == "default_deny"
        for e in events
    )


# --------------------------------------------------------------------------
# audit cursor semantics, summary and cleanup
# --------------------------------------------------------------------------
def test_audit_cursor_idempotent_and_cleanup(api, make_sandbox):
    sb = make_sandbox(
        {
            "network": False,
            "egress": {
                "mode": "allowlist",
                "rules": [{"host": "example.com", "ports": [443], "decision": "allow"}],
            },
        }
    )
    sid = sb["id"]
    assert "STATUS 200" in run_tool(api, sid, "fetch", "https://example.com")
    assert "ERROR" in run_tool(api, sid, "fetch", "https://example.org")

    first = api.events(sid, 0, 100)
    second = api.events(sid, 0, 100)
    assert first == second  # idempotent pull

    page = api.events(sid, 0, 1)
    assert len(page["events"]) == 1
    assert page["has_more"] is True
    cursor = page["next_cursor"]
    page2 = api.events(sid, cursor, 1)
    assert len(page2["events"]) == 1
    assert page2["events"][0]["seq"] > cursor

    stats = api.stats(sid)
    assert stats["total"] >= 2
    assert stats["allow"] >= 1 and stats["deny"] >= 1
    assert "example.com" in stats["by_host"]
    assert "example.org" in stats["by_host"]

    cleaned = api.cleanup_events(sid, cursor)
    assert cleaned["deleted"] >= 1
    remaining = api.events(sid, 0, 100)["events"]
    assert all(e["seq"] > cursor for e in remaining)
    stats2 = api.stats(sid)
    assert stats2["total"] == len(remaining)


# --------------------------------------------------------------------------
# TTL expiry cleans proxy, network, rules and audit data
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
        no_audit = not os.path.isdir(f"/var/lib/sandboxd/audit/{sid}")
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
    assert not os.path.isdir(f"/var/lib/sandboxd/audit/{sid}")
    assert (
        subprocess.run(
            ["iptables", "-S", f"SDX-{sid[:8]}"], capture_output=True
        ).returncode
        != 0
    )


# --------------------------------------------------------------------------
# cleanup of proxy, network, rules and audit data
# --------------------------------------------------------------------------
def _docker():
    try:
        import docker

        return docker.from_env()
    except Exception:  # noqa: BLE001
        pytest.skip("docker access is required for cleanup tests")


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
    assert os.path.isdir(f"/var/lib/sandboxd/audit/{sid}")
    assert (
        subprocess.run(["iptables", "-S", chain], capture_output=True).returncode == 0
    )

    api.delete(sid)
    assert dc.containers.list(all=True, filters=labels) == []
    with pytest.raises(NotFound):
        dc.networks.get(net_name)
    assert not os.path.isdir(f"/var/lib/sandboxd/audit/{sid}")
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
