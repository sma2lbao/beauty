"""fetch 的 URL 安全策略:解析校验、IP 绑定、robots.txt 与同 host 限速。

从 fetch.py 拆出,保持 FetchClient 聚焦抓取流程;本模块不持有 HTTP 客户端,
robots 正文由调用方传入的回调按已校验 IP 拉取。
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit


class FetchError(Exception):
    """抓取失败;code 直接作为工具错误码(数据类错误,由执行器转信封)。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str = "",
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.retryable = retryable


#: 默认 UA(带产品标识,便于对方站点识别与限流沟通)。
USER_AGENT = "beauty-moon-tool-service/0.1 (+fetch)"
#: 允许的 URL scheme。
ALLOWED_SCHEMES = ("http", "https")
#: 主机解析器:host, port → 地址列表(测试可注入,避免真实 DNS)。
Resolver = Callable[[str, int], Awaitable[list[str]]]


@dataclass(slots=True)
class PinnedTarget:
    """把校验过的地址钉进请求:URL 指向 IP,Host/SNI 仍是原主机名。"""

    url: str
    host_header: str
    extensions: dict[str, Any]


def pin_target(
    url: str, scheme: str, host: str, port: int, address: str
) -> PinnedTarget:
    """按校验通过的 IP 改写目标 URL;HTTP 用 Host 头、HTTPS 用 sni_hostname。"""

    parts = urlsplit(url)
    ip_host = f"[{address}]" if ":" in address else address
    pinned = urlunsplit(
        (scheme, f"{ip_host}:{port}", parts.path or "/", parts.query, "")
    )
    default_port = 443 if scheme == "https" else 80
    host_text = f"[{host}]" if ":" in host else host
    host_header = host_text if port == default_port else f"{host_text}:{port}"
    extensions: dict[str, Any] = {}
    if scheme == "https":
        extensions["sni_hostname"] = host
    return PinnedTarget(url=pinned, host_header=host_header, extensions=extensions)


def conditional_headers(entry: dict[str, Any] | None) -> dict[str, str]:
    """从缓存条目导出 304 协商头(有过期条目才有)。"""

    if not entry:
        return {}
    headers: dict[str, str] = {}
    etag = entry.get("etag")
    last_modified = entry.get("last_modified")
    if etag:
        headers["If-None-Match"] = str(etag)
    if last_modified:
        headers["If-Modified-Since"] = str(last_modified)
    return headers


#: CGNAT 共享地址段(100.64.0.0/10):RFC 6598 非公网,部分 Python 版本
#: 的 is_private 尚未覆盖,这里显式拒绝。
_CGNAT_V4 = ipaddress.ip_network("100.64.0.0/10")


def is_public_address(raw: str) -> bool:
    """判断地址是否为公网单播:内网/回环/链路本地/CGNAT/组播/保留/未指定拒绝。"""

    try:
        address = ipaddress.ip_address(raw)
    except ValueError:
        return False
    if address.version == 6 and address.ipv4_mapped is not None:
        return is_public_address(str(address.ipv4_mapped))
    if address.version == 4 and address in _CGNAT_V4:
        return False
    return not (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    )


async def default_resolver(host: str, port: int) -> list[str]:
    """用系统解析器把主机名解析成地址列表(去重,保持顺序)。"""

    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses: list[str] = []
    for info in infos:
        address = info[4][0]
        if address not in addresses:
            addresses.append(address)
    return addresses


def parse_target(url: str) -> tuple[str, str, int]:
    """校验并解析 URL,返回 (scheme, host, port);非法 URL 抛 FetchError。"""

    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise FetchError("tool.invalid_args", f"URL 不合法:{exc}") from exc
    scheme = (parts.scheme or "").lower()
    if scheme not in ALLOWED_SCHEMES:
        raise FetchError("tool.invalid_args", "只允许抓取 http/https URL")
    if parts.username or parts.password:
        raise FetchError("tool.invalid_args", "URL 不允许携带用户名或密码")
    host = parts.hostname
    if not host:
        raise FetchError("tool.invalid_args", "URL 缺少主机名")
    try:
        port = parts.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise FetchError("tool.invalid_args", f"URL 端口不合法:{exc}") from exc
    return scheme, host.lower(), port


#: robots.txt 的 User-Agent 匹配 token(取 USER_AGENT 的 product 段)。
ROBOTS_AGENT_TOKEN = USER_AGENT.split("/", 1)[0].lower()
#: robots.txt 缓存时长(秒)。
ROBOTS_CACHE_TTL_SECONDS = 3600
#: robots.txt 响应体读取上限(字节)。
ROBOTS_MAX_BYTES = 64 * 1024
#: 规则条目: (是否允许, 路径模式)。
RobotsRule = tuple[bool, str]


def _robots_match(pattern: str, path: str) -> bool:
    """robots 路径模式匹配:支持 * 通配与 $ 结尾锚点(其余按前缀)。"""
    if not pattern:
        return False
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    regex = "".join(
        ".*" if part == "*" else re.escape(part)
        for part in re.split(r"(\*)", body)
        if part
    )
    if not regex:
        return False
    regex = "^" + regex + ("$" if anchored else "")
    return re.match(regex, path) is not None


def parse_robots(text: str) -> list[RobotsRule]:
    """解析 robots.txt,返回当前 UA 生效的规则(最长匹配优先,同级 Allow 胜出)。"""
    groups: list[tuple[list[str], list[RobotsRule]]] = []
    agents: list[str] = []
    rules: list[RobotsRule] = []
    in_rules = False
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        field, value = line.split(":", 1)
        field = field.strip().lower()
        value = value.strip()
        if field == "user-agent":
            if in_rules:
                groups.append((agents, rules))
                agents, rules, in_rules = [], [], False
            agents.append(value.lower())
        elif field in ("allow", "disallow"):
            if not agents:
                continue
            in_rules = True
            if not value:
                continue
            rules.append((field == "allow", value))
        elif field == "sitemap":
            continue
    if agents:
        groups.append((agents, rules))
    specific: list[RobotsRule] = []
    wildcard: list[RobotsRule] = []
    for group_agents, group_rules in groups:
        if any(agent == "*" for agent in group_agents):
            wildcard.extend(group_rules)
        if any(
            agent in ROBOTS_AGENT_TOKEN or ROBOTS_AGENT_TOKEN in agent
            for agent in group_agents
        ):
            specific.extend(group_rules)
    return specific if specific else wildcard


def robots_allows(rules: list[RobotsRule], path: str) -> bool:
    """按最长匹配判定 path 是否允许;无命中默认允许。"""
    best: tuple[int, bool] | None = None
    for allow, pattern in rules:
        if not _robots_match(pattern, path):
            continue
        length = len(pattern)
        if best is None or length > best[0] or (length == best[0] and allow):
            best = (length, allow)
    return True if best is None else best[1]


class FetchPolicy:
    """单客户端实例的抓取策略状态:robots 缓存、同 host 限速与时钟注入。"""

    def __init__(
        self,
        *,
        robots_enabled: bool = False,
        host_interval: float = 0.0,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._robots_enabled = robots_enabled
        self._host_interval = max(0.0, host_interval)
        self._monotonic = monotonic
        self._sleep = sleep
        self._robots_cache: dict[str, tuple[float, list[RobotsRule]]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._last_at: dict[str, float] = {}

    async def throttle(self, host: str, port: int) -> None:
        """同 host 最小请求间隔(token 串行化 + 时钟注入,测试零等待)。"""
        interval = self._host_interval
        if interval <= 0:
            return
        key = f"{host}:{port}"
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            now = self._monotonic()
            last = self._last_at.get(key)
            if last is not None:
                wait = last + interval - now
                if wait > 0:
                    await self._sleep(wait)
                    now = self._monotonic()
            self._last_at[key] = now

    async def check_robots(
        self,
        target: str,
        scheme: str,
        host: str,
        port: int,
        address: str,
        fetch_robots: Callable[..., Awaitable[tuple[int, bytes]]],
    ) -> None:
        """遵守 robots.txt(按 host 缓存 1 小时);禁止路径报 tool.fetch_blocked。"""
        if not self._robots_enabled:
            return
        key = f"{scheme}://{host}:{port}"
        now = self._monotonic()
        cached = self._robots_cache.get(key)
        if cached is None or now - cached[0] > ROBOTS_CACHE_TTL_SECONDS:
            status, body = await fetch_robots(scheme, host, port, address)
            rules = (
                parse_robots(body.decode("utf-8", "replace")) if status == 200 else []
            )
            self._robots_cache[key] = (now, rules)
            cached = self._robots_cache[key]
        parts = urlsplit(target)
        path = parts.path or "/"
        if parts.query:
            path = f"{path}?{parts.query}"
        if not robots_allows(cached[1], path):
            raise FetchError(
                "tool.fetch_blocked",
                f"robots.txt 禁止抓取该路径:{path}",
                hint="目标站点的 robots.txt 不允许抓取,换其他来源",
            )
