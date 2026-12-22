"""Egress policy normalization and evaluation (stdlib only)."""

from __future__ import annotations

import ipaddress
import re

DEFAULT_PORTS = [443]
MAX_RULES = 256
MAX_PORTS_PER_RULE = 4096

_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


class PolicyError(ValueError):
    def __init__(self, message: str, reason: str = "invalid_host"):
        self.reason = reason
        super().__init__(message)


# --------------------------------------------------------------------------
# host / rule validation
# --------------------------------------------------------------------------
def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
        return True
    except ValueError:
        return False


def _normalize_plain_host(host: str) -> str:
    if not host:
        raise PolicyError("host must not be empty", "blocked_address")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in host):
        raise PolicyError("host contains whitespace or control characters")
    bracketed = host[1:-1] if host.startswith("[") and host.endswith("]") else host
    if _is_ip_literal(bracketed):
        raise PolicyError("IP literal targets are not allowed", "blocked_address")
    if any(ch in host for ch in ":/?#@[]\\*"):
        raise PolicyError("host contains forbidden characters")
    if (
        host in ("localhost", "localhost.localdomain")
        or host.endswith(".localhost")
        or host.endswith(".local")
        or host.endswith(".internal")
    ):
        raise PolicyError("local/internal hostnames are not allowed", "blocked_address")
    if len(host) > 253 or ".." in host or host.startswith(".") or host.endswith("."):
        raise PolicyError("invalid hostname")
    labels = host.split(".")
    if len(labels) < 2:
        raise PolicyError("host must be a complete domain name")
    for label in labels:
        if not _LABEL_RE.match(label):
            raise PolicyError("invalid hostname label")
    if all(ch.isdigit() or ch == "." for ch in host) or labels[-1].isdigit():
        raise PolicyError("IP literal targets are not allowed", "blocked_address")
    return host


def normalize_host(raw, allow_wildcard: bool = False) -> str:
    if not isinstance(raw, str):
        raise PolicyError("host must be a string")
    host = raw.strip().lower()
    if host.endswith("."):
        host = host[:-1]
    if allow_wildcard and host.startswith("*."):
        if host.count("*") != 1:
            raise PolicyError("invalid wildcard host")
        suffix = _normalize_plain_host(host[2:])
        return "*." + suffix
    return _normalize_plain_host(host)


def normalize_ports(raw) -> list[int]:
    if raw is None:
        return list(DEFAULT_PORTS)
    if not isinstance(raw, list):
        raise PolicyError("ports must be a list")
    if not raw:
        raise PolicyError("ports must not be empty")
    if len(raw) > MAX_PORTS_PER_RULE:
        raise PolicyError("too many ports in rule")
    out = set()
    for p in raw:
        if isinstance(p, bool) or not isinstance(p, int):
            raise PolicyError("port must be an integer")
        if not 1 <= p <= 65535:
            raise PolicyError("port out of range 1..65535")
        out.add(p)
    return sorted(out)


def normalize_rule(raw) -> dict:
    if not isinstance(raw, dict):
        raise PolicyError("rule must be an object")
    if set(raw.keys()) - {"host", "ports", "decision"}:
        raise PolicyError("unsupported fields in rule")
    if "host" not in raw or "decision" not in raw:
        raise PolicyError("rule requires host and decision")
    host = normalize_host(raw["host"], allow_wildcard=True)
    ports = normalize_ports(raw.get("ports"))
    decision = raw["decision"]
    if decision not in ("allow", "deny"):
        raise PolicyError("decision must be 'allow' or 'deny'")
    return {"host": host, "ports": ports, "decision": decision}


def normalize_create_policy(raw) -> dict:
    if not isinstance(raw, dict):
        raise PolicyError("egress must be an object")
    if set(raw.keys()) - {"mode", "default", "rules"}:
        raise PolicyError("unsupported fields in egress policy")
    if raw.get("mode") != "allowlist":
        raise PolicyError("egress.mode must be 'allowlist'")
    if raw.get("default", "deny") != "deny":
        raise PolicyError("egress.default must be 'deny'")
    rules = raw.get("rules")
    if not isinstance(rules, list) or not rules:
        raise PolicyError("egress.rules must contain at least one allow rule")
    if len(rules) > MAX_RULES:
        raise PolicyError("too many egress rules")
    normalized = [normalize_rule(r) for r in rules]
    if not any(r["decision"] == "allow" for r in normalized):
        raise PolicyError("egress.rules must contain at least one allow rule")
    return {"mode": "allowlist", "default": "deny", "rules": normalized}


def normalize_runtime_policy(raw) -> dict:
    if not isinstance(raw, dict):
        raise PolicyError("policy must be an object")
    mode = raw.get("mode")
    if mode == "public":
        if set(raw.keys()) - {"mode", "default", "rules"}:
            raise PolicyError("unsupported fields in egress policy")
        if raw.get("default", "deny") != "deny":
            raise PolicyError("egress.default must be 'deny'")
        if raw.get("rules"):
            raise PolicyError("public policy must not contain rules")
        return {"mode": "public", "default": "deny", "rules": []}
    return normalize_create_policy(raw)


def host_matches(pattern: str, host: str) -> bool:
    if pattern.startswith("*."):
        suffix = pattern[2:]
        return host.endswith("." + suffix) and host != suffix
    return host == pattern


def evaluate_policy(policy, host, port) -> tuple[str, str, dict | None]:
    """Return (decision, reason, matched_rule). Always fail-closed."""
    try:
        normalized = normalize_host(host)
    except PolicyError as exc:
        return "deny", exc.reason, None
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        return "deny", "invalid_host", None
    if policy is None:
        return "deny", "policy_unavailable", None
    mode = policy.get("mode")
    if mode == "public":
        return "allow", "public", None
    if mode != "allowlist":
        return "deny", "policy_unavailable", None
    rules = policy.get("rules")
    if not isinstance(rules, list):
        return "deny", "policy_unavailable", None
    allow_rule = None
    deny_rule = None
    for rule in rules:
        if not isinstance(rule, dict):
            return "deny", "policy_unavailable", None
        try:
            if rule.get("decision") not in ("allow", "deny"):
                return "deny", "policy_unavailable", None
            ports = rule.get("ports")
            if not isinstance(ports, list):
                return "deny", "policy_unavailable", None
            pattern = rule.get("host")
            if not isinstance(pattern, str):
                return "deny", "policy_unavailable", None
            if host_matches(pattern, normalized) and port in ports:
                if rule["decision"] == "deny" and deny_rule is None:
                    deny_rule = rule
                elif rule["decision"] == "allow" and allow_rule is None:
                    allow_rule = rule
        except Exception:  # noqa: BLE001
            return "deny", "policy_unavailable", None
    if deny_rule is not None:
        return "deny", "explicit_deny", deny_rule
    if allow_rule is not None:
        return "allow", "allowed_rule", allow_rule
    return "deny", "default_deny", None
