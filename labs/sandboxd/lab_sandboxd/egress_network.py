"""IP classification, DNS pinning and pinned TCP connect (stdlib only)."""

from __future__ import annotations

import contextlib
import ipaddress
import socket
import threading

from lab_sandboxd.egress_policy import PolicyError

_CGNAT = ipaddress.ip_network("100.64.0.0/10")


class ResolveError(Exception):
    pass


class BlockedTarget(ResolveError):
    def __init__(self, ip):
        self.ip = str(ip)
        super().__init__(f"resolved address is blocked: {self.ip}")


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
