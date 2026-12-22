"""HTTP/CONNECT proxy request handler (stdlib only)."""

from __future__ import annotations

import contextlib
import json
import re
import socketserver
import sys
import time
from urllib.parse import urlsplit

from lab_sandboxd import egress_network as net
from lab_sandboxd.egress_policy import (
    PolicyError,
    evaluate_policy,
    normalize_host,
)
from lab_sandboxd.egress_relay import _relay


class EmptyRequest(Exception):
    pass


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

    @staticmethod
    def _error_response(status: int, reason: str, detail: str = "") -> bytes:
        body = json.dumps({"error": reason, "detail": detail}).encode("utf-8")
        text = _STATUS_TEXT.get(status, "Error")
        return (
            f"HTTP/1.1 {status} {text}\r\n"
            "Content-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Connection: close\r\n"
            "\r\n"
        ).encode("ascii") + body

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
        resp = self._error_response(status, reason, detail)
        written = len(resp)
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
        # Persist the deny event before the client can observe the response,
        # so an immediate audit query sees the event deterministically.
        with contextlib.suppress(OSError):
            conn.sendall(resp)

    def _check_and_connect(self, conn, host, port, method, started, allow_reason, rule):
        """Policy check, DNS pinning and TCP connect. Returns upstream or None."""
        policy = self.server.policy
        decision, reason, matched = evaluate_policy(policy, host, port)
        if decision != "allow":
            self._deny(conn, 403, reason, host, port, matched, None, method, started)
            return None
        try:
            ip = net.resolve_target(
                host,
                port,
                self.server.blocked_networks,
                resolver=self.server.resolver,
                timeout=self.server.dns_timeout,
            )
        except net.BlockedTarget as exc:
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
        except net.ResolveError as exc:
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
            upstream = net.connect_pinned(ip, port, self.server.connect_timeout)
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
