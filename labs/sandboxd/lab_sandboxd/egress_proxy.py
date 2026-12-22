#!/usr/bin/env python3
"""sandboxd egress policy engine and local HTTP/CONNECT egress proxy.

This file is imported by sandboxd for policy validation and also mounted into
each per-sandbox proxy container as its entrypoint.  It uses only the Python
standard library.

Fail-closed rules:
  * missing or malformed policy -> deny
  * private/loopback/link-local/reserved/multicast/CGNAT/metadata addresses -> deny
  * DNS resolution failure/timeout -> deny
  * DNS results are validated in full; one selected validated IP is pinned and
    never re-resolved for that connection
  * non-HTTP(S) protocols -> deny
"""

from __future__ import annotations

import contextlib
import fcntl
import ipaddress
import json
import os
import re
import select
import socket
import socketserver
import sys
import threading
import time
import uuid
from urllib.parse import urlsplit

DEFAULT_PORTS = [443]
MAX_RULES = 256
MAX_PORTS_PER_RULE = 4096

_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_CGNAT = ipaddress.ip_network("100.64.0.0/10")
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal")


class PolicyError(ValueError):
    def __init__(self, message: str, reason: str = "invalid_host"):
        self.reason = reason
        super().__init__(message)


class ResolveError(Exception):
    pass


class EmptyRequest(Exception):
    pass


class BlockedTarget(ResolveError):
    def __init__(self, ip):
        self.ip = str(ip)
        super().__init__(f"resolved address is blocked: {self.ip}")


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


# --------------------------------------------------------------------------
# IP / DNS pinning
# --------------------------------------------------------------------------
def normalize_ip(addr):
    if isinstance(addr, (ipaddress.IPv4Address, ipaddress.IPv6Address)):
        ip = addr
    else:
        ip = ipaddress.ip_address(str(addr).split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip


def is_blocked_ip(addr, blocked_networks=()) -> bool:
    try:
        ip = normalize_ip(addr)
    except ValueError:
        return True
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return True
    if ip.version == 4 and ip in _CGNAT:
        return True
    if not ip.is_global:
        return True
    if ip.version == 6:
        if ip.sixtofour is not None and is_blocked_ip(ip.sixtofour):
            return True
        if ip.teredo is not None:
            for embedded in ip.teredo:
                if is_blocked_ip(embedded):
                    return True
    for net in blocked_networks:
        try:
            if ip.version == net.version and ip in net:
                return True
        except TypeError:
            continue
    return False


def parse_blocked_cidrs(raw) -> list:
    nets = []
    for item in raw:
        if not item:
            continue
        try:
            nets.append(ipaddress.ip_network(str(item).strip(), strict=False))
        except ValueError as exc:
            raise PolicyError(f"invalid blocked CIDR: {item}") from exc
    return nets


def resolve_target(
    host, port, blocked_networks=(), resolver=None, timeout: float = 5.0
):
    """Resolve and validate every result, then return one pinned IP.

    The caller must connect to the returned IP without resolving again.
    """
    resolver = resolver or socket.getaddrinfo
    outcome: dict = {}

    def _run():
        try:
            outcome["infos"] = resolver(host, port, 0, socket.SOCK_STREAM)
        except Exception as exc:  # noqa: BLE001
            outcome["error"] = exc

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        raise ResolveError("dns resolution timed out")
    if "error" in outcome:
        raise ResolveError(str(outcome["error"]))
    infos = outcome.get("infos") or []
    if not infos:
        raise ResolveError("no addresses returned")

    ips = []
    seen = set()
    for info in infos:
        try:
            ip = normalize_ip(info[4][0])
        except (ValueError, IndexError, TypeError) as exc:
            raise ResolveError("invalid address returned") from exc
        if ip not in seen:
            seen.add(ip)
            ips.append(ip)
    for ip in ips:
        if is_blocked_ip(ip, blocked_networks):
            raise BlockedTarget(ip)
    return ips[0]


def connect_pinned(ip, port: int, timeout: float) -> socket.socket:
    """Connect to an already-validated IP literal; never resolves DNS."""
    family = socket.AF_INET6 if ip.version == 6 else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect((str(ip), port))
    except Exception:
        with contextlib.suppress(OSError):
            sock.close()
        raise
    return sock


# --------------------------------------------------------------------------
# audit writer
# --------------------------------------------------------------------------
class AuditWriter:
    def __init__(
        self,
        path: str,
        internal_id: str,
        caller_id: str,
        max_bytes: int = 2 * 1024 * 1024,
    ):
        self.path = path
        self.internal_id = internal_id or ""
        self.caller_id = caller_id or ""
        self.max_bytes = max_bytes
        self._lock = threading.Lock()
        directory = os.path.dirname(path) or "."
        os.makedirs(directory, exist_ok=True)
        self._seq = self._load_seq()

    @property
    def lock_path(self) -> str:
        return self.path + ".lock"

    @property
    def seq_path(self) -> str:
        return self.path + ".seq"

    def _load_seq(self) -> int:
        try:
            with open(self.seq_path, encoding="utf-8") as f:
                return int(f.read().strip())
        except (OSError, ValueError):
            pass
        try:
            with open(self.path, encoding="utf-8") as f:
                last = 0
                for line in f:
                    try:
                        last = max(last, int(json.loads(line).get("seq", 0)))
                    except (ValueError, TypeError):
                        continue
                return last
        except OSError:
            return 0

    def write(self, **fields) -> None:
        try:
            with self._lock:
                os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
                with open(self.lock_path, "a+", encoding="utf-8") as lf:
                    fcntl.flock(lf, fcntl.LOCK_EX)
                    try:
                        self._seq += 1
                        event = {
                            "seq": self._seq,
                            "id": uuid.uuid4().hex,
                            "sandbox_id": self.caller_id or self.internal_id,
                            "sandboxd_id": self.internal_id,
                            "host": fields.get("host"),
                            "port": fields.get("port"),
                            "resolved_ip": fields.get("resolved_ip"),
                            "decision": fields.get("decision", "deny"),
                            "reason": fields.get("reason", ""),
                            "rule": fields.get("rule"),
                            "method": fields.get("method"),
                            "status": fields.get("status"),
                            "bytes_in": int(fields.get("bytes_in", 0) or 0),
                            "bytes_out": int(fields.get("bytes_out", 0) or 0),
                            "duration_ms": int(fields.get("duration_ms", 0) or 0),
                            "started_at": fields.get("started_at", time.time()),
                        }
                        with open(self.path, "a", encoding="utf-8") as f:
                            f.write(json.dumps(event, separators=(",", ":")) + "\n")
                        tmp = self.seq_path + ".tmp"
                        with open(tmp, "w", encoding="utf-8") as f:
                            f.write(str(self._seq))
                        os.replace(tmp, self.seq_path)
                        try:
                            if os.path.getsize(self.path) > self.max_bytes:
                                self._trim_locked()
                        except OSError:
                            pass
                    finally:
                        fcntl.flock(lf, fcntl.LOCK_UN)
        except Exception as exc:  # noqa: BLE001
            print(f"audit write failed: {exc}", file=sys.stderr, flush=True)

    def _trim_locked(self) -> None:
        with open(self.path, encoding="utf-8") as f:
            lines = f.readlines()
        if len(lines) <= 1:
            return
        keep = lines[len(lines) // 2 :]
        tmp = self.path + ".trim"
        with open(tmp, "w", encoding="utf-8") as f:
            f.writelines(keep)
        os.replace(tmp, self.path)


# --------------------------------------------------------------------------
# proxy server
# --------------------------------------------------------------------------
_STATUS_TEXT = {
    200: "OK",
    400: "Bad Request",
    403: "Forbidden",
    405: "Method Not Allowed",
    502: "Bad Gateway",
    504: "Gateway Timeout",
}


def _parse_authority(target: str, default_port: int = 443):
    t = target.strip()
    if not t or "://" in t or "/" in t or "@" in t or "?" in t or "#" in t:
        raise PolicyError("invalid authority")
    if t.startswith("["):
        end = t.find("]")
        if end < 0:
            raise PolicyError("invalid authority")
        host = t[1:end]
        rest = t[end + 1 :]
        if rest:
            if not rest.startswith(":"):
                raise PolicyError("invalid authority")
            port_text = rest[1:]
        else:
            port_text = ""
    else:
        if t.count(":") > 1:
            raise PolicyError("invalid authority")
        if ":" in t:
            host, port_text = t.rsplit(":", 1)
        else:
            host, port_text = t, ""
    if port_text:
        if not port_text.isdigit():
            raise PolicyError("invalid port")
        port = int(port_text)
    else:
        port = default_port
    if not 1 <= port <= 65535:
        raise PolicyError("invalid port")
    return host, port


def _parse_request(head: bytes):
    text = head.decode("latin-1")
    lines = text.split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) != 3:
        raise PolicyError("malformed request line")
    method, target, version = parts
    if not re.match(r"^HTTP/\d\.\d$", version):
        raise PolicyError("unsupported HTTP version")
    if not re.match(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]+$", method):
        raise PolicyError("malformed method")
    headers = []
    for line in lines[1:]:
        if not line:
            continue
        if ":" not in line:
            raise PolicyError("malformed header")
        name, value = line.split(":", 1)
        headers.append((name.strip(), value.strip()))
    return method, target, version, headers


class EgressProxyHandler(socketserver.BaseRequestHandler):
    def handle(self):
        conn = self.request
        started = time.time()
        try:
            head, rest = self._read_header(conn)
            method, target, version, headers = _parse_request(head)
        except EmptyRequest:
            return
        except Exception as exc:  # noqa: BLE001
            self._deny(
                conn,
                400,
                "unsupported_protocol",
                None,
                None,
                None,
                None,
                None,
                started,
                str(exc),
            )
            return
        try:
            if method.upper() == "CONNECT":
                self._handle_connect(conn, target, started, rest)
            else:
                self._handle_http(conn, method, target, version, headers, rest, started)
        except Exception as exc:  # noqa: BLE001
            print(f"proxy error: {exc}", file=sys.stderr, flush=True)
            with contextlib.suppress(Exception):
                self._deny(
                    conn,
                    502,
                    "proxy_error",
                    None,
                    None,
                    None,
                    None,
                    method,
                    started,
                    str(exc),
                )

    @staticmethod
    def _read_header(conn, timeout: float = 20.0, max_bytes: int = 65536):
        conn.settimeout(timeout)
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = conn.recv(4096)
            if not chunk:
                if not buf:
                    raise EmptyRequest()
                raise ValueError("connection closed before request header")
            buf += chunk
            if len(buf) > max_bytes:
                raise ValueError("request header too large")
        head, _, rest = buf.partition(b"\r\n\r\n")
        return head, rest

    def _send_error(self, conn, status: int, reason: str, detail: str = "") -> int:
        body = json.dumps({"error": reason, "detail": detail}).encode("utf-8")
        text = _STATUS_TEXT.get(status, "Error")
        resp = (
            f"HTTP/1.1 {status} {text}\r\n"
            "Content-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Connection: close\r\n"
            "\r\n"
        ).encode("ascii") + body
        with contextlib.suppress(OSError):
            conn.sendall(resp)
        return len(resp)

    def _audit(
        self,
        *,
        host,
        port,
        resolved_ip,
        decision,
        reason,
        rule=None,
        method=None,
        status=None,
        bytes_in=0,
        bytes_out=0,
        started=None,
    ):
        self.server.audit.write(
            host=host,
            port=port,
            resolved_ip=resolved_ip,
            decision=decision,
            reason=reason,
            rule=rule,
            method=method,
            status=status,
            bytes_in=bytes_in,
            bytes_out=bytes_out,
            duration_ms=int((time.time() - (started or time.time())) * 1000),
            started_at=started or time.time(),
        )

    def _deny(
        self,
        conn,
        status,
        reason,
        host,
        port,
        rule,
        resolved_ip,
        method,
        started,
        detail="",
    ):
        written = self._send_error(conn, status, reason, detail)
        self._audit(
            host=host,
            port=port,
            resolved_ip=resolved_ip,
            decision="deny",
            reason=reason,
            rule=rule,
            method=method,
            status=status,
            bytes_in=0,
            bytes_out=written,
            started=started,
        )

    def _check_and_connect(self, conn, host, port, method, started, allow_reason, rule):
        """Policy check, DNS pinning and TCP connect. Returns upstream or None."""
        policy = self.server.policy
        decision, reason, matched = evaluate_policy(policy, host, port)
        if decision != "allow":
            self._deny(conn, 403, reason, host, port, matched, None, method, started)
            return None
        try:
            ip = resolve_target(
                host,
                port,
                self.server.blocked_networks,
                resolver=self.server.resolver,
                timeout=self.server.dns_timeout,
            )
        except BlockedTarget as exc:
            self._deny(
                conn,
                403,
                "blocked_address",
                host,
                port,
                matched,
                exc.ip,
                method,
                started,
            )
            return None
        except ResolveError as exc:
            self._deny(
                conn,
                502,
                "dns_failure",
                host,
                port,
                matched,
                None,
                method,
                started,
                str(exc),
            )
            return None
        try:
            upstream = connect_pinned(ip, port, self.server.connect_timeout)
        except TimeoutError:
            self._deny(
                conn, 504, "timeout", host, port, matched, str(ip), method, started
            )
            return None
        except OSError as exc:
            self._deny(
                conn,
                502,
                "connect_error",
                host,
                port,
                matched,
                str(ip),
                method,
                started,
                str(exc),
            )
            return None
        return upstream, ip, matched, reason

    def _handle_connect(self, conn, target, started, rest):
        try:
            host_raw, port = _parse_authority(target, 443)
        except PolicyError as exc:
            self._deny(
                conn,
                400,
                "invalid_host",
                None,
                None,
                None,
                None,
                "CONNECT",
                started,
                str(exc),
            )
            return
        try:
            host = normalize_host(host_raw)
        except PolicyError as exc:
            self._deny(
                conn,
                403,
                exc.reason,
                host_raw,
                port,
                None,
                None,
                "CONNECT",
                started,
                str(exc),
            )
            return
        result = self._check_and_connect(
            conn, host, port, "CONNECT", started, None, None
        )
        if result is None:
            return
        upstream, ip, rule, allow_reason = result
        try:
            conn.sendall(
                b"HTTP/1.1 200 Connection Established\r\n"
                b"Proxy-Agent: sandboxd-egress\r\n\r\n"
            )
            initial = len(rest)
            if rest:
                upstream.sendall(rest)
            bytes_in, bytes_out, _ = _relay(conn, upstream, self.server.relay_timeout)
            self._audit(
                host=host,
                port=port,
                resolved_ip=str(ip),
                decision="allow",
                reason=allow_reason,
                rule=rule,
                method="CONNECT",
                status=200,
                bytes_in=initial + bytes_in,
                bytes_out=bytes_out,
                started=started,
            )
        finally:
            with contextlib.suppress(OSError):
                upstream.close()

    def _handle_http(self, conn, method, target, version, headers, rest, started):
        if "://" not in target:
            self._deny(
                conn,
                400,
                "unsupported_protocol",
                None,
                None,
                None,
                None,
                method,
                started,
                "only HTTP proxy requests and CONNECT are supported",
            )
            return
        try:
            parts = urlsplit(target)
            scheme = parts.scheme.lower()
        except ValueError as exc:
            self._deny(
                conn,
                400,
                "invalid_host",
                None,
                None,
                None,
                None,
                method,
                started,
                str(exc),
            )
            return
        if scheme != "http":
            self._deny(
                conn,
                405,
                "unsupported_protocol",
                None,
                None,
                None,
                None,
                method,
                started,
                f"scheme {scheme!r} is not supported; use CONNECT for HTTPS",
            )
            return
        if parts.username is not None or parts.password is not None:
            self._deny(
                conn,
                403,
                "invalid_host",
                parts.hostname,
                None,
                None,
                None,
                method,
                started,
                "userinfo in proxy target is not allowed",
            )
            return
        host_raw = parts.hostname
        try:
            port = parts.port if parts.port is not None else 80
        except ValueError as exc:
            self._deny(
                conn,
                400,
                "invalid_host",
                host_raw,
                None,
                None,
                None,
                method,
                started,
                str(exc),
            )
            return
        try:
            host = normalize_host(host_raw or "")
        except PolicyError as exc:
            self._deny(
                conn,
                403,
                exc.reason,
                host_raw,
                port,
                None,
                None,
                method,
                started,
                str(exc),
            )
            return

        result = self._check_and_connect(conn, host, port, method, started, None, None)
        if result is None:
            return
        upstream, ip, rule, allow_reason = result
        try:
            path = parts.path or "/"
            if parts.query:
                path = f"{path}?{parts.query}"
            lines = [f"{method} {path} {version}"]
            for name, value in headers:
                lower = name.lower()
                if lower in (
                    "proxy-connection",
                    "proxy-authorization",
                    "connection",
                    "keep-alive",
                    "host",
                ):
                    continue
                lines.append(f"{name}: {value}")
            host_header = host if port == 80 else f"{host}:{port}"
            lines.append(f"Host: {host_header}")
            lines.append("Connection: close")
            payload = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1", "replace")
            upstream.sendall(payload)
            initial_in = 0
            if rest:
                upstream.sendall(rest)
                initial_in = len(rest)
            bytes_in, bytes_out, status = _relay(
                conn, upstream, self.server.relay_timeout, capture_status=True
            )
            self._audit(
                host=host,
                port=port,
                resolved_ip=str(ip),
                decision="allow",
                reason=allow_reason,
                rule=rule,
                method=method,
                status=status,
                bytes_in=initial_in + bytes_in,
                bytes_out=bytes_out,
                started=started,
            )
        finally:
            with contextlib.suppress(OSError):
                upstream.close()


def _relay(
    client: socket.socket,
    upstream: socket.socket,
    idle_timeout: float,
    capture_status: bool = False,
):
    """Relay bytes bidirectionally.

    Returns (client_to_upstream, upstream_to_client, status).
    """
    bytes_in = 0
    bytes_out = 0
    status = None
    first = b""
    client_open = True
    upstream_open = True
    while client_open or upstream_open:
        readers = []
        if client_open:
            readers.append(client)
        if upstream_open and (True):
            readers.append(upstream)
        if not readers:
            break
        try:
            ready, _, _ = select.select(readers, [], [], idle_timeout)
        except (OSError, ValueError):
            break
        if not ready:
            break
        for sock in ready:
            try:
                data = sock.recv(65536)
            except (TimeoutError, OSError):
                data = b""
            if sock is client:
                if not data:
                    client_open = False
                    with contextlib.suppress(OSError):
                        upstream.shutdown(socket.SHUT_WR)
                    continue
                try:
                    upstream.sendall(data)
                except OSError:
                    return bytes_in, bytes_out, status
                bytes_in += len(data)
            else:
                if not data:
                    return bytes_in, bytes_out, status
                try:
                    client.sendall(data)
                except OSError:
                    return bytes_in, bytes_out, status
                bytes_out += len(data)
                if capture_status and status is None:
                    first += data
                    if len(first) > 16:
                        match = re.match(rb"HTTP/\d\.\d\s+(\d{3})", first)
                        if match:
                            status = int(match.group(1))
    return bytes_in, bytes_out, status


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
