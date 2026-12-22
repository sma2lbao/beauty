import json
import socket
import threading
import time

import pytest
from lab_sandboxd import egress_network
from lab_sandboxd import egress_proxy as e


# --------------------------------------------------------------------------
# policy validation and normalization
# --------------------------------------------------------------------------
def test_policy_normalization_defaults_and_port_dedupe():
    policy = e.normalize_create_policy(
        {
            "mode": "allowlist",
            "default": "deny",
            "rules": [
                {
                    "host": " API.Example.COM. ",
                    "ports": [8443, 443, 443],
                    "decision": "allow",
                },
                {"host": "*.Trusted.Test", "decision": "allow"},
            ],
        }
    )
    assert policy["rules"][0] == {
        "host": "api.example.com",
        "ports": [443, 8443],
        "decision": "allow",
    }
    assert policy["rules"][1] == {
        "host": "*.trusted.test",
        "ports": [443],
        "decision": "allow",
    }


@pytest.mark.parametrize(
    "host",
    [
        "",
        "localhost",
        "LOCALHOST.",
        "localhost.localdomain",
        "foo.localhost",
        "foo.local",
        "foo.internal",
        "127.0.0.1",
        "10.0.0.1",
        "::1",
        "[::1]",
        "http://example.com",
        "example.com:443",
        "example.com/path",
        "user@example.com",
        "exa mple.com",
        "*.example.com",  # wildcard only allowed in rules
        "*.*.example.com",
        "foo.*.example.com",
        "*.",
        "singlelabel",
        "a..example.com",
        "-bad.example.com",
        "bad-.example.com",
    ],
)
def test_invalid_hosts_rejected(host):
    with pytest.raises(e.PolicyError):
        e.normalize_host(host, allow_wildcard=False)


@pytest.mark.parametrize(
    "raw",
    [
        None,
        {},
        {"mode": "public", "rules": [{"host": "example.com", "decision": "allow"}]},
        {
            "mode": "allowlist",
            "default": "allow",
            "rules": [{"host": "example.com", "decision": "allow"}],
        },
        {"mode": "allowlist", "rules": []},
        {"mode": "allowlist", "rules": [{"host": "example.com", "decision": "deny"}]},
        {"mode": "allowlist", "rules": [{"host": "example.com", "decision": "maybe"}]},
        {
            "mode": "allowlist",
            "rules": [{"host": "example.com", "ports": [0], "decision": "allow"}],
        },
        {
            "mode": "allowlist",
            "rules": [{"host": "example.com", "ports": [70000], "decision": "allow"}],
        },
        {
            "mode": "allowlist",
            "rules": [{"host": "example.com", "ports": "443", "decision": "allow"}],
        },
        {
            "mode": "allowlist",
            "rules": [{"host": "example.com", "decision": "allow"}],
            "extra": 1,
        },
        {
            "mode": "allowlist",
            "rules": [{"host": "example.com", "decision": "allow", "extra": 1}],
        },
    ],
)
def test_invalid_policies_rejected(raw):
    with pytest.raises(e.PolicyError):
        e.normalize_create_policy(raw)


# --------------------------------------------------------------------------
# matching semantics
# --------------------------------------------------------------------------
def _policy():
    return e.normalize_create_policy(
        {
            "mode": "allowlist",
            "default": "deny",
            "rules": [
                {"host": "api.example.com", "ports": [443, 8443], "decision": "allow"},
                {"host": "*.trusted.test", "ports": [443], "decision": "allow"},
                {"host": "blocked.example.com", "ports": [443], "decision": "deny"},
                {"host": "both.example.com", "ports": [443], "decision": "allow"},
                {"host": "both.example.com", "ports": [443], "decision": "deny"},
            ],
        }
    )


@pytest.mark.parametrize(
    "host,port,decision,reason",
    [
        ("api.example.com", 443, "allow", "allowed_rule"),
        ("API.EXAMPLE.COM.", 443, "allow", "allowed_rule"),
        ("api.example.com", 8443, "allow", "allowed_rule"),
        ("api.example.com", 80, "deny", "default_deny"),
        ("api.example.com", 8080, "deny", "default_deny"),
        ("x.trusted.test", 443, "allow", "allowed_rule"),
        ("a.b.trusted.test", 443, "allow", "allowed_rule"),
        ("trusted.test", 443, "deny", "default_deny"),  # wildcard must not match apex
        ("blocked.example.com", 443, "deny", "explicit_deny"),
        ("both.example.com", 443, "deny", "explicit_deny"),  # deny beats allow
        ("unlisted.example.com", 443, "deny", "default_deny"),
        ("localhost", 443, "deny", "blocked_address"),
        ("127.0.0.1", 443, "deny", "blocked_address"),
        ("169.254.169.254", 443, "deny", "blocked_address"),
    ],
)
def test_evaluate_policy(host, port, decision, reason):
    got = e.evaluate_policy(_policy(), host, port)
    assert got[0] == decision
    assert got[1] == reason


def test_evaluate_policy_fail_closed():
    assert e.evaluate_policy(None, "example.com", 443)[:2] == (
        "deny",
        "policy_unavailable",
    )
    assert e.evaluate_policy({"mode": "weird"}, "example.com", 443)[:2] == (
        "deny",
        "policy_unavailable",
    )
    public = e.normalize_runtime_policy({"mode": "public", "default": "deny"})
    assert e.evaluate_policy(public, "example.com", 443)[:2] == ("allow", "public")
    assert e.evaluate_policy(public, "localhost", 443)[:2] == (
        "deny",
        "blocked_address",
    )
    assert e.evaluate_policy(public, "127.0.0.1", 443)[:2] == (
        "deny",
        "blocked_address",
    )


# --------------------------------------------------------------------------
# blocked IP ranges
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "ip,blocked",
    [
        ("10.0.0.1", True),
        ("172.16.0.1", True),
        ("172.31.255.254", True),
        ("192.168.1.1", True),
        ("127.0.0.1", True),
        ("169.254.169.254", True),
        ("169.254.0.23", True),
        ("100.64.0.1", True),
        ("100.127.255.254", True),
        ("0.0.0.0", True),
        ("224.0.0.1", True),
        ("240.0.0.1", True),
        ("255.255.255.255", True),
        ("::", True),
        ("::1", True),
        ("fc00::1", True),
        ("fd12:3456::1", True),
        ("fe80::1", True),
        ("ff02::1", True),
        ("::ffff:10.0.0.1", True),
        ("::ffff:127.0.0.1", True),
        ("1.1.1.1", False),
        ("8.8.8.8", False),
        ("2606:4700:4700::1111", False),
    ],
)
def test_ip_blocking(ip, blocked):
    assert e.is_blocked_ip(ip) is blocked


def test_configured_blocked_cidr():
    nets = e.parse_blocked_cidrs(["101.33.78.123/32", "203.0.113.0/24"])
    assert e.is_blocked_ip("101.33.78.123", nets)
    assert e.is_blocked_ip("203.0.113.5", nets)
    assert not e.is_blocked_ip("1.1.1.1", nets)


# --------------------------------------------------------------------------
# DNS pinning
# --------------------------------------------------------------------------
def test_resolve_validates_all_results_and_pins_one_ip():
    calls = []

    def resolver(host, port, family, typ):
        calls.append((host, port))
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", port)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", port)),
        ]

    ip = e.resolve_target("example.test", 443, (), resolver=resolver, timeout=2)
    assert str(ip) == "1.1.1.1"
    assert len(calls) == 1


def test_resolve_rejects_any_blocked_result():
    def resolver(host, port, family, typ):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", port)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", port)),
        ]

    with pytest.raises(e.BlockedTarget) as exc:
        e.resolve_target("rebind.test", 443, (), resolver=resolver, timeout=2)
    assert exc.value.ip == "10.0.0.5"


def test_resolve_timeout_and_failure():
    def slow(*args, **kwargs):
        time.sleep(1)
        return []

    with pytest.raises(e.ResolveError):
        e.resolve_target("slow.test", 443, (), resolver=slow, timeout=0.05)

    def broken(*args, **kwargs):
        raise socket.gaierror("nope")

    with pytest.raises(e.ResolveError):
        e.resolve_target("broken.test", 443, (), resolver=broken, timeout=1)


def test_connect_pinned_never_calls_dns(monkeypatch):
    calls = []

    class FakeSocket:
        def settimeout(self, timeout):
            calls.append(("timeout", timeout))

        def connect(self, address):
            calls.append(("connect", address))

        def close(self):
            calls.append(("close",))

    def fail_getaddrinfo(*args, **kwargs):
        raise AssertionError("getaddrinfo must not be called by connect_pinned")

    monkeypatch.setattr(e.socket, "socket", lambda family, typ: FakeSocket())
    monkeypatch.setattr(e.socket, "getaddrinfo", fail_getaddrinfo)
    e.connect_pinned(e.normalize_ip("1.1.1.1"), 443, 1.0)
    assert ("connect", ("1.1.1.1", 443)) in calls


# --------------------------------------------------------------------------
# proxy fail-closed behavior
# --------------------------------------------------------------------------
def _start_server(policy, tmp_path, resolver=None, blocked_networks=()):
    audit = e.AuditWriter(
        str(tmp_path / "events.jsonl"), "internal-id", "caller-id", 1_000_000
    )
    server = e.EgressProxyServer(
        ("127.0.0.1", 0),
        policy,
        blocked_networks,
        audit,
        connect_timeout=1,
        dns_timeout=1,
        relay_timeout=2,
        resolver=resolver,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, server.server_address[1], audit


def _proxy_request(port, raw):
    with socket.create_connection(("127.0.0.1", port), 3) as sock:
        sock.settimeout(5)
        sock.sendall(raw)
        data = b""
        while True:
            try:
                chunk = sock.recv(4096)
            except TimeoutError:
                break
            if not chunk:
                break
            data += chunk
        return data


def _events(tmp_path):
    path = tmp_path / "events.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def test_proxy_missing_policy_fails_closed(tmp_path):
    server, port, _ = _start_server(None, tmp_path)
    try:
        resp = _proxy_request(
            port, b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n"
        )
        assert b"403" in resp
        events = _events(tmp_path)
        assert events and events[-1]["decision"] == "deny"
        assert events[-1]["reason"] == "policy_unavailable"
    finally:
        server.shutdown()
        server.server_close()


def test_proxy_blocks_localhost_and_non_http(tmp_path):
    policy = e.normalize_runtime_policy({"mode": "public", "default": "deny"})
    server, port, _ = _start_server(policy, tmp_path)
    try:
        for target in (
            b"127.0.0.1:443",
            b"localhost:443",
            b"[::1]:443",
            b"169.254.169.254:80",
            b"1.1.1.1:443",
        ):
            resp = _proxy_request(
                port, b"CONNECT " + target + b" HTTP/1.1\r\nHost: x\r\n\r\n"
            )
            assert b"403" in resp
        resp = _proxy_request(
            port, b"GET ftp://example.com/file HTTP/1.1\r\nHost: example.com\r\n\r\n"
        )
        assert b"405" in resp
        resp = _proxy_request(
            port, b"GET /origin-form HTTP/1.1\r\nHost: example.com\r\n\r\n"
        )
        assert b"400" in resp
        reasons = [ev["reason"] for ev in _events(tmp_path)]
        assert reasons.count("blocked_address") >= 5
        assert "unsupported_protocol" in reasons
    finally:
        server.shutdown()
        server.server_close()


def test_proxy_dns_rebinding_and_pinned_ip(tmp_path):
    """First connection resolves public and pins it; a new connection
    re-resolves (no cache) and is denied when DNS now returns a private IP."""
    calls = []
    connect_calls = []

    def resolver(host, port, family, typ):
        calls.append(host)
        if len(calls) == 1:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", port))]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", port))]

    def fake_connect(ip, port, timeout):
        connect_calls.append((str(ip), port))
        server_side, client_side = socket.socketpair()

        def respond():
            try:
                client_side.settimeout(3)
                client_side.recv(4096)
                client_side.sendall(
                    b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n"
                    b"Connection: close\r\n\r\nok"
                )
            finally:
                client_side.close()

        threading.Thread(target=respond, daemon=True).start()
        return server_side

    original = egress_network.connect_pinned
    egress_network.connect_pinned = fake_connect
    policy = e.normalize_runtime_policy({"mode": "public", "default": "deny"})
    server, port, _ = _start_server(policy, tmp_path, resolver=resolver)
    try:
        first = _proxy_request(
            port,
            b"GET http://pin.test/ HTTP/1.1\r\n"
            b"Host: pin.test\r\n"
            b"Proxy-Connection: keep-alive\r\n\r\n",
        )
        assert b"200 OK" in first and first.endswith(b"ok")
        second = _proxy_request(
            port,
            b"GET http://pin.test/ HTTP/1.1\r\nHost: pin.test\r\n\r\n",
        )
        assert b"403" in second
        assert calls == ["pin.test", "pin.test"]  # per-connection evaluation, no cache
        assert connect_calls == [("1.1.1.1", 80)]  # pinned, never re-resolved
        events = _events(tmp_path)
        assert events[0]["decision"] == "allow"
        assert events[0]["resolved_ip"] == "1.1.1.1"
        assert events[1]["decision"] == "deny"
        assert events[1]["reason"] == "blocked_address"
        assert events[1]["resolved_ip"] == "10.0.0.5"
    finally:
        egress_network.connect_pinned = original
        server.shutdown()
        server.server_close()


def test_audit_buffer_is_bounded_and_sequences_continue(tmp_path):
    writer = e.AuditWriter(str(tmp_path / "events.jsonl"), "sid", "cid", max_bytes=600)
    for _ in range(100):
        writer.write(host="example.com", port=443, decision="allow", reason="public")
    lines = (tmp_path / "events.jsonl").read_text().splitlines()
    assert 0 < len(lines) < 100
    seqs = [json.loads(line)["seq"] for line in lines]
    assert seqs == sorted(seqs)
    assert seqs[-1] == 100
    assert (tmp_path / "events.jsonl").stat().st_size <= 1000
