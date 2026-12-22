"""End-to-end egress policy tests against a running sandboxd.

Run with:
  SANDBOXD_URL=http://127.0.0.1:8088 \
  SANDBOXD_TOKEN=$(grep '^SANDBOXD_TOKEN=' /etc/sandboxd/sandboxd.env | cut -d= -f2) \
  uv run pytest -q tests/test_egress_e2e.py

Requires: sandboxd running with SANDBOXD_EGRESS_PROXY_ENABLED=1, Docker access
on the test host (for cleanup/stop tests), and outbound internet access.
"""

from __future__ import annotations

import json
import os
import shlex
import urllib.error
import urllib.parse
import urllib.request

import pytest

BASE = os.environ.get("SANDBOXD_URL", "http://127.0.0.1:8088").rstrip("/")
TOKEN = os.environ.get("SANDBOXD_TOKEN", "")
HOST_PRIVATE_IP = os.environ.get("SANDBOXD_HOST_PRIVATE_IP", "10.8.0.14")
HOST_PUBLIC_IP = os.environ.get("SANDBOXD_HOST_PUBLIC_IP", "101.33.78.123")
REQUIRE_E2E = os.environ.get("SANDBOXD_REQUIRE_E2E", "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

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
        if REQUIRE_E2E:
            pytest.fail("SANDBOXD_REQUIRE_E2E=1 but SANDBOXD_TOKEN is not set")
        pytest.skip("SANDBOXD_TOKEN is not set")
    try:
        urllib.request.urlopen(BASE + "/healthz", timeout=3).read()
    except Exception as exc:  # noqa: BLE001
        message = f"sandboxd is not reachable at {BASE}: {exc}"
        if REQUIRE_E2E:
            pytest.fail(f"SANDBOXD_REQUIRE_E2E=1 but {message}")
        pytest.skip(message)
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
def _docker():
    try:
        import docker

        return docker.from_env()
    except Exception as exc:  # noqa: BLE001
        if REQUIRE_E2E:
            pytest.fail(f"SANDBOXD_REQUIRE_E2E=1 but docker access failed: {exc}")
        pytest.skip("docker access is required for cleanup tests")
