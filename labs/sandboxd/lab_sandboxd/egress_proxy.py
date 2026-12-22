#!/usr/bin/env python3
"""sandboxd egress policy engine and local HTTP/CONNECT egress proxy facade.

This module is the compatibility entrypoint used by sandboxd and mounted into
proxy containers.  The implementation is split across the stdlib-only
``egress_*`` modules in this package.
"""

from __future__ import annotations

import socket  # re-exported for tests and monkeypatch compatibility

from lab_sandboxd.egress_audit import AuditWriter
from lab_sandboxd.egress_handler import (
    EgressProxyHandler,
    EmptyRequest,
    _parse_authority,
    _parse_request,
)
from lab_sandboxd.egress_network import (
    BlockedTarget,
    ResolveError,
    connect_pinned,
    is_blocked_ip,
    normalize_ip,
    parse_blocked_cidrs,
    resolve_target,
)
from lab_sandboxd.egress_policy import (
    DEFAULT_PORTS,
    MAX_PORTS_PER_RULE,
    MAX_RULES,
    PolicyError,
    evaluate_policy,
    host_matches,
    normalize_create_policy,
    normalize_host,
    normalize_ports,
    normalize_rule,
    normalize_runtime_policy,
)
from lab_sandboxd.egress_relay import _relay
from lab_sandboxd.egress_server import EgressProxyServer, main

__all__ = [
    "AuditWriter",
    "BlockedTarget",
    "DEFAULT_PORTS",
    "EmptyRequest",
    "EgressProxyHandler",
    "EgressProxyServer",
    "MAX_PORTS_PER_RULE",
    "MAX_RULES",
    "PolicyError",
    "ResolveError",
    "_parse_authority",
    "_parse_request",
    "_relay",
    "connect_pinned",
    "evaluate_policy",
    "host_matches",
    "is_blocked_ip",
    "main",
    "normalize_create_policy",
    "normalize_host",
    "normalize_ip",
    "normalize_ports",
    "normalize_rule",
    "normalize_runtime_policy",
    "parse_blocked_cidrs",
    "resolve_target",
    "socket",
]


if __name__ == "__main__":
    main()
