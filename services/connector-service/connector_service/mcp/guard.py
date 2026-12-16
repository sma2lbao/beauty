"""出站 MCP URL 校验。

连接器服务会为用户配置的任意 MCP Server 发起出站请求，因此必须在协议握手前
拦住私网、回环、链路本地、云元数据等地址。白名单按主机名精确匹配，用于显式
放行自建内网 MCP Server。
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Sequence
from urllib.parse import urlsplit

from common.errors import AppError


class MCPBlockedTargetError(AppError):
    """目标地址命中内网/本机等禁止出站范围。"""

    def __init__(
        self, url: str, *, host: str = "", addresses: Sequence[str] = ()
    ) -> None:
        detail = ", ".join(addresses) if addresses else "本机地址"
        super().__init__(
            "connector.mcp_target_blocked",
            f"MCP 目标地址不允许出站:{host or url}(命中 {detail})",
            details={"url": url, "host": host, "addresses": list(addresses)},
        )


CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")
LOCALHOST_NAMES = frozenset({"localhost", "localhost.localdomain"})


def _parse_host(url: str) -> tuple[str, str]:
    try:
        parsed = urlsplit(url)
    except ValueError as exc:
        raise AppError("connector.mcp_url_invalid", "MCP URL 不合法") from exc
    if parsed.scheme not in {"http", "https"}:
        raise AppError("connector.mcp_url_invalid", "MCP URL 必须是 http(s)")
    if parsed.username or parsed.password:
        raise AppError("connector.mcp_url_invalid", "MCP URL 不允许携带用户信息")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise AppError("connector.mcp_url_invalid", "MCP URL 缺少主机名")
    return host, parsed.path


def is_blocked_address(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return True
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return bool(
        ip.is_private
        or ip in CGNAT_NETWORK
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def _is_localhost(host: str) -> bool:
    normalized = host.lower().rstrip(".")
    return normalized in LOCALHOST_NAMES or normalized.endswith(".localhost")


def _literal_address(host: str) -> str | None:
    try:
        return str(ipaddress.ip_address(host.strip("[]")))
    except ValueError:
        return None


def _resolve(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None)
    return [str(info[4][0]) for info in infos]


async def assert_url_allowed(
    url: str,
    *,
    allowed_hosts: Sequence[str] = (),
) -> None:
    """在建立 MCP 连接前校验目标 URL。"""
    host, _ = _parse_host(url)
    allowed = {item.strip().lower() for item in allowed_hosts if item.strip()}
    if host in allowed:
        return
    literal = _literal_address(host)
    if literal is not None:
        if is_blocked_address(literal):
            raise MCPBlockedTargetError(url, host=host, addresses=[literal])
        return
    if _is_localhost(host):
        raise MCPBlockedTargetError(url, host=host)
    try:
        addresses = await asyncio.to_thread(_resolve, host)
    except OSError:
        # 解析失败交给真实连接报错，避免把 DNS 抖动变成假阳性拒绝。
        return
    blocked = [address for address in addresses if is_blocked_address(address)]
    if blocked:
        raise MCPBlockedTargetError(url, host=host, addresses=blocked)
