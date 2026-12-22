"""Threaded egress proxy server and CLI entrypoint (stdlib only)."""

from __future__ import annotations

import json
import os
import socketserver
import sys

from lab_sandboxd.egress_audit import AuditWriter
from lab_sandboxd.egress_handler import EgressProxyHandler
from lab_sandboxd.egress_network import parse_blocked_cidrs
from lab_sandboxd.egress_policy import PolicyError, normalize_runtime_policy


class EgressProxyServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address,
        policy,
        blocked_networks,
        audit: AuditWriter,
        *,
        connect_timeout: float = 5.0,
        dns_timeout: float = 5.0,
        relay_timeout: float = 300.0,
        resolver=None,
    ):
        self.policy = policy
        self.blocked_networks = blocked_networks
        self.audit = audit
        self.connect_timeout = connect_timeout
        self.dns_timeout = dns_timeout
        self.relay_timeout = relay_timeout
        self.resolver = resolver
        super().__init__(server_address, EgressProxyHandler)


def main() -> None:
    port = int(os.getenv("PROXY_PORT", "3128"))
    policy = None
    policy_error = None
    raw_policy = os.getenv("EGRESS_POLICY")
    if not raw_policy:
        policy_error = "EGRESS_POLICY is missing"
    else:
        try:
            policy = normalize_runtime_policy(json.loads(raw_policy))
        except Exception as exc:  # noqa: BLE001
            policy_error = str(exc)

    blocked = []
    try:
        blocked = parse_blocked_cidrs(
            [x for x in os.getenv("EGRESS_BLOCKED_CIDRS", "").split(",") if x.strip()]
        )
    except PolicyError as exc:
        policy = None
        policy_error = str(exc)

    audit = AuditWriter(
        os.getenv("AUDIT_FILE", "/audit/events.jsonl"),
        os.getenv("SANDBOXD_INTERNAL_ID", ""),
        os.getenv("SANDBOXD_CALLER_ID", ""),
        int(os.getenv("EGRESS_MAX_AUDIT_BYTES", str(2 * 1024 * 1024))),
    )
    server = EgressProxyServer(
        ("0.0.0.0", port),
        policy,
        blocked,
        audit,
        connect_timeout=float(os.getenv("EGRESS_CONNECT_TIMEOUT", "5")),
        dns_timeout=float(os.getenv("EGRESS_DNS_TIMEOUT", "5")),
        relay_timeout=float(os.getenv("EGRESS_RELAY_TIMEOUT", "300")),
    )
    if policy_error:
        print(
            f"egress proxy policy unavailable: {policy_error}",
            file=sys.stderr,
            flush=True,
        )
    print(
        f"egress proxy listening on :{port} "
        f"mode={(policy or {}).get('mode', 'unavailable')}",
        file=sys.stderr,
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
