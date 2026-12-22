"""End-to-end egress policy tests against a running sandboxd."""

from __future__ import annotations

from tests.e2e_helpers import (
    HOST_PRIVATE_IP,
    HOST_PUBLIC_IP,
    _docker,
    last_status,
    run_tool,
)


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
