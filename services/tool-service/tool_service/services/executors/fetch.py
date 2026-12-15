"""fetch 执行器:只读抓取公网文本(SSRF 防护 + 大小/跳转上限)。

与知识库检索不同,fetch 不代理任何下游服务,直接由本服务发起 HTTP GET:
因此必须自己守住边界(设计「工具服务安全边界」):

- 只允许 http/https,拒绝 URL 内置用户名/密码;
- 解析出的**所有**地址必须是公网单播,内网/回环/链路本地/保留段一律拒绝
  (防 SSRF 打内网服务或云元数据);
- 每一跳重定向都重新做地址校验(防「公网 302 到 127.0.0.1」绕过);
- 只接受文本型 content-type(HTML/JSON/XML/Markdown/纯文本)与 PDF;HTML/PDF
  经 fetch_extract 抽取正文(HTML→Markdown、PDF→文本),其余原样返回;
  响应体按字节上限截断,文本按字符上限截断;
- 可选主机允许列表(空 = 任意公网主机),供部署侧收紧出口。

错误都是模型可见的数据(tool.* 信封里的 code),不是 API 错误。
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
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from tool_service.services.executors.fetch_cache import (
    FetchCache,
    cache_key,
    is_fresh,
)
from tool_service.services.executors.fetch_credentials import (
    CredentialError,
    CredentialResolver,
    FetchCredential,
)
from tool_service.services.executors.fetch_extract import (
    ExtractedPage,
    extract_html,
    extract_pdf,
    is_html_content,
    is_pdf_content,
)

#: 结果文本上限(低于 MAX_TOOL_CHARS=25000,给信封字段留余量)。
MAX_FETCH_TEXT_CHARS = 20_000
#: 单次抓取字节上限(超出截断并标记 truncated,不报错)。
DEFAULT_FETCH_MAX_BYTES = 1024 * 1024
#: 默认超时;实际请求超时由 descriptor.timeout_seconds 与执行编排兜底。
DEFAULT_FETCH_TIMEOUT_SECONDS = 15.0
#: 默认最多跟随的重定向跳数。
DEFAULT_FETCH_MAX_REDIRECTS = 3
#: 视为文本的 content-type(前缀匹配);其余按二进制拒绝。
TEXT_CONTENT_TYPES = (
    "text/",
    "application/json",
    "application/ld+json",
    "application/xml",
    "application/xhtml+xml",
    "application/rss+xml",
    "application/atom+xml",
    "application/yaml",
    "application/x-yaml",
    "application/toml",
)
#: 允许的 URL scheme。
ALLOWED_SCHEMES = ("http", "https")
#: 默认 UA(带产品标识,便于对方站点识别与限流沟通)。
USER_AGENT = "beauty-moon-tool-service/0.1 (+fetch)"
#: 重定向状态码。
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
#: content-type 里的 charset 参数。
_CHARSET_RE = re.compile(r"charset=([A-Za-z0-9_.:-]+)", re.IGNORECASE)
#: 错误响应体截断长度(只进 hint)。
ERROR_BODY_CHARS = 300

#: 主机解析器:host, port → 地址列表(测试可注入,避免真实 DNS)。
Resolver = Callable[[str, int], Awaitable[list[str]]]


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


@dataclass(slots=True)
class _FetchedResponse:
    """单次 GET 的结果(正文经字节上限截断;etag/last_modified 供缓存协商)。"""

    status: int
    location: str | None
    content_type: str
    body: bytes
    truncated: bool
    etag: str | None
    last_modified: str | None


@dataclass(slots=True)
class _PinnedTarget:
    """把校验过的地址钉进请求:URL 指向 IP,Host/SNI 仍是原主机名。"""

    url: str
    host_header: str
    extensions: dict[str, Any]


def _pin_target(
    url: str, scheme: str, host: str, port: int, address: str
) -> _PinnedTarget:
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
    return _PinnedTarget(url=pinned, host_header=host_header, extensions=extensions)


def _conditional_headers(entry: dict[str, Any] | None) -> dict[str, str]:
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


def _charset(content_type: str) -> str | None:
    """从 content-type 里取 charset(小写);没有则 None。"""

    match = _CHARSET_RE.search(content_type)
    return match.group(1).lower() if match else None


def _is_text(content_type: str) -> bool:
    """content-type 是否属于可当文本返回的类型;空值按文本处理。"""

    normalized = content_type.strip().lower()
    if not normalized:
        return True
    return any(
        normalized.startswith(prefix) or normalized.split(";")[0].strip() == prefix
        for prefix in TEXT_CONTENT_TYPES
    )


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


class FetchClient:
    """只读抓取客户端;测试可注入 transport 与 resolver(零网络)。"""

    def __init__(
        self,
        *,
        timeout_seconds: float = DEFAULT_FETCH_TIMEOUT_SECONDS,
        max_bytes: int = DEFAULT_FETCH_MAX_BYTES,
        max_redirects: int = DEFAULT_FETCH_MAX_REDIRECTS,
        allowed_hosts: tuple[str, ...] | list[str] = (),
        transport: httpx.AsyncBaseTransport | None = None,
        resolver: Resolver | None = None,
        extract: bool = True,
        cache: FetchCache | None = None,
        cache_ttl_seconds: int = 900,
        clock: Callable[[], float] = time.time,
        respect_robots: bool = False,
        per_host_min_interval_seconds: float = 0.0,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        credentials: CredentialResolver | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            timeout=timeout_seconds,
            transport=transport,
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT},
        )
        self._max_bytes = max(1, max_bytes)
        self._max_redirects = max(0, max_redirects)
        self._allowed_hosts = tuple(
            host.strip().lower().lstrip(".")
            for host in allowed_hosts
            if host and host.strip()
        )
        self._resolver: Resolver = resolver or default_resolver
        self._timeout_seconds = timeout_seconds
        self._extract = extract
        self._cache = cache
        self._cache_ttl_seconds = cache_ttl_seconds
        self._clock = clock
        self._respect_robots = respect_robots
        self._per_host_min_interval_seconds = max(0.0, per_host_min_interval_seconds)
        self._monotonic = monotonic
        self._sleep = sleep
        self._robots: dict[str, tuple[float, list[RobotsRule]]] = {}
        self._throttle_locks: dict[str, asyncio.Lock] = {}
        self._last_request_at: dict[str, float] = {}
        self._credentials = credentials

    async def aclose(self) -> None:
        """关闭底层 HTTP 客户端、缓存后端与凭据解析客户端(若装配)。"""

        await self._client.aclose()
        if self._cache is not None:
            await self._cache.aclose()
        if self._credentials is not None:
            await self._credentials.aclose()

    def _check_allowed_host(self, host: str) -> None:
        """主机允许列表校验(空列表 = 任意公网主机)。"""

        if not self._allowed_hosts:
            return
        for allowed in self._allowed_hosts:
            if host == allowed or host.endswith("." + allowed):
                return
        raise FetchError(
            "tool.fetch_blocked",
            f"目标主机 {host} 不在允许列表内",
            hint=f"允许的主机:{', '.join(self._allowed_hosts)}",
        )

    async def _check_public(self, host: str, port: int) -> list[str]:
        """允许列表 + 公网地址校验(解析失败按不可达处理);返回校验过的地址列表。"""

        self._check_allowed_host(host)
        try:
            addresses = await self._resolver(host, port)
        except OSError as exc:
            raise FetchError(
                "tool.fetch_blocked",
                f"无法解析目标主机 {host}",
                hint=str(exc),
                retryable=True,
            ) from exc
        if not addresses:
            raise FetchError(
                "tool.fetch_blocked", f"无法解析目标主机 {host}", retryable=True
            )
        if not all(is_public_address(address) for address in addresses):
            raise FetchError(
                "tool.fetch_blocked",
                f"拒绝访问非公网地址:{host}",
                hint="内网、回环、链路本地与保留地址不允许抓取",
            )
        return addresses

    async def _throttle(self, host: str, port: int) -> None:
        """同 host 最小请求间隔(token 串行化 + 时钟注入,测试零等待)。"""
        interval = self._per_host_min_interval_seconds
        if interval <= 0:
            return
        key = f"{host}:{port}"
        lock = self._throttle_locks.setdefault(key, asyncio.Lock())
        async with lock:
            now = self._monotonic()
            last = self._last_request_at.get(key)
            if last is not None:
                wait = last + interval - now
                if wait > 0:
                    await self._sleep(wait)
                    now = self._monotonic()
            self._last_request_at[key] = now

    async def _fetch_robots(
        self, scheme: str, host: str, port: int, address: str
    ) -> list[RobotsRule]:
        """抓当前 host 的 robots.txt;取不到/非 200/异常一律放行(空规则)。"""
        url = f"{scheme}://{host}:{port}/robots.txt"
        pinned = _pin_target(url, scheme, host, port, address)
        try:
            async with self._client.stream(
                "GET",
                pinned.url,
                headers={"Host": pinned.host_header},
                extensions=pinned.extensions,
                timeout=min(self._timeout_seconds, 5.0),
            ) as response:
                if response.status_code != 200:
                    return []
                buffer = bytearray()
                async for chunk in response.aiter_bytes():
                    buffer += chunk[: max(0, ROBOTS_MAX_BYTES - len(buffer))]
                    if len(buffer) >= ROBOTS_MAX_BYTES:
                        break
        except Exception:  # noqa: BLE001 - robots 不可得按放行处理
            return []
        return parse_robots(bytes(buffer).decode("utf-8", "replace"))

    async def _check_robots(
        self, target: str, scheme: str, host: str, port: int, address: str
    ) -> None:
        """遵守 robots.txt(按 host 缓存 1 小时);禁止路径报 tool.fetch_blocked。"""
        if not self._respect_robots:
            return
        key = f"{scheme}://{host}:{port}"
        now = self._monotonic()
        cached = self._robots.get(key)
        if cached is None or now - cached[0] > ROBOTS_CACHE_TTL_SECONDS:
            rules = await self._fetch_robots(scheme, host, port, address)
            self._robots[key] = (now, rules)
            cached = self._robots[key]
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

    async def get(
        self,
        url: str,
        *,
        account_id: str | None = None,
        connection_id: str | None = None,
    ) -> dict[str, Any]:
        """抓取一个 URL:按校验通过的 IP 直连,重定向逐跳重新校验;TTL 内命中缓存。

        传 connection_id 时走连接器凭据注入:凭据只附加到白名单主机,
        鉴权请求不读写共享缓存(避免私有内容进共享缓存)。
        """

        original = url
        key = cache_key(url)
        use_cache = (
            self._cache is not None
            and self._cache_ttl_seconds > 0
            and not connection_id
        )
        entry: dict[str, Any] | None = None
        if use_cache:
            assert self._cache is not None
            entry = await self._cache.get(key)
            if entry is not None and is_fresh(
                entry, now=self._clock(), ttl_seconds=self._cache_ttl_seconds
            ):
                payload = entry.get("payload")
                if isinstance(payload, dict):
                    return {**payload, "cached": True}
        credential: FetchCredential | None = None
        if connection_id:
            if self._credentials is None or not account_id:
                raise FetchError(
                    "tool.executor_unavailable",
                    "fetch 凭据注入未启用",
                    hint="服务端未开启 TOOL__FETCH_CONNECTOR_CREDENTIALS_ENABLED",
                )
            try:
                credential = await self._credentials.resolve(account_id, connection_id)
            except CredentialError as exc:
                raise FetchError(
                    exc.code,
                    exc.message,
                    hint=exc.hint,
                    retryable=exc.retryable,
                ) from exc
        validators = _conditional_headers(entry)
        target = url
        response: _FetchedResponse | None = None
        for hop in range(self._max_redirects + 1):
            scheme, host, port = parse_target(target)
            addresses = await self._check_public(host, port)
            await self._check_robots(target, scheme, host, port, addresses[0])
            await self._throttle(host, port)
            hop_headers: dict[str, str] = dict(validators) if hop == 0 else {}
            if credential is not None:
                authorization = credential.authorization_for(host)
                if authorization:
                    hop_headers["Authorization"] = authorization
            response = await self._request(
                target,
                scheme=scheme,
                host=host,
                port=port,
                address=addresses[0],
                extra_headers=hop_headers or None,
            )
            if response.status == 304:
                payload = entry.get("payload") if entry is not None else None
                if not isinstance(payload, dict) or hop != 0:
                    raise FetchError(
                        "tool.fetch_failed",
                        "目标返回 304(没有可复用的缓存条目)",
                    )
                if use_cache and self._cache is not None:
                    await self._cache.set(
                        key,
                        {
                            "payload": payload,
                            "stored_at": self._clock(),
                            "etag": response.etag or entry.get("etag"),
                            "last_modified": response.last_modified
                            or entry.get("last_modified"),
                        },
                    )
                return {**payload, "cached": True}
            if response.status in REDIRECT_STATUSES and response.location:
                target = urljoin(target, response.location)
                continue
            break
        else:
            raise FetchError(
                "tool.too_many_redirects",
                f"重定向超过 {self._max_redirects} 跳",
                hint="直接抓取最终地址,或换成 raw 链接",
            )
        if response is None:  # pragma: no cover - 循环至少执行一次
            raise FetchError("tool.fetch_failed", "抓取失败")
        status = response.status
        content_type = response.content_type
        body = response.body
        bytes_truncated = response.truncated

        if status == 404:
            raise FetchError(
                "tool.not_found",
                "目标返回 404(不存在或无权限)",
                hint=_body_hint(body, content_type),
            )
        if 400 <= status < 500:
            raise FetchError(
                "tool.fetch_failed",
                f"目标返回 {status}",
                hint=_body_hint(body, content_type),
            )
        if status >= 500:
            raise FetchError(
                "tool.fetch_failed",
                f"目标返回 {status}",
                hint=_body_hint(body, content_type),
                retryable=True,
            )
        if is_pdf_content(content_type):
            page = extract_pdf(body) if self._extract else None
            if page is None:
                raise FetchError(
                    "tool.unsupported_content",
                    "目标 PDF 无法抽取文本(损坏、加密或纯扫描件)",
                    hint="fetch 只读文本内容,PDF 需要文本层才能抽取",
                )
            payload = self._result(
                original, target, status, content_type, len(body), page
            )
        else:
            if not _is_text(content_type):
                raise FetchError(
                    "tool.unsupported_content",
                    "目标不是文本内容("
                    f"{content_type.split(';')[0].strip() or '未知类型'})",
                    hint=(
                        "fetch 只读文本(HTML/JSON/XML/Markdown/纯文本),"
                        "不下载图片与二进制"
                    ),
                )
            text = _decode(body, content_type)
            page_html: ExtractedPage | None = None
            if self._extract and is_html_content(content_type):
                page_html = extract_html(text, content_type, target)
            if page_html is not None:
                text = page_html.markdown
                text_truncated = page_html.truncated
            else:
                text_truncated = len(text) > MAX_FETCH_TEXT_CHARS
                if text_truncated:
                    text = text[:MAX_FETCH_TEXT_CHARS]
            payload = {
                "url": original,
                "final_url": target,
                "status": status,
                "content_type": content_type,
                "bytes": len(body),
                "truncated": bool(bytes_truncated or text_truncated),
                "extracted": page_html is not None,
                "title": page_html.title if page_html is not None else None,
                "description": page_html.description if page_html is not None else None,
                "links": page_html.links if page_html is not None else [],
                "text": text,
            }
        if use_cache and self._cache is not None:
            await self._cache.set(
                key,
                {
                    "payload": payload,
                    "stored_at": self._clock(),
                    "etag": response.etag,
                    "last_modified": response.last_modified,
                },
            )
        return {**payload, "cached": False}

    def _result(
        self,
        original: str,
        target: str,
        status: int,
        content_type: str,
        byte_count: int,
        page: ExtractedPage,
    ) -> dict[str, Any]:
        """组装抽取型结果(PDF 与 HTML 抽取共用同一信封形状)。"""

        return {
            "url": original,
            "final_url": target,
            "status": status,
            "content_type": content_type,
            "bytes": byte_count,
            "truncated": page.truncated,
            "extracted": True,
            "title": page.title,
            "description": page.description,
            "links": page.links,
            "pdf_pages": page.pdf_pages,
            "text": page.markdown,
        }

    async def _request(
        self,
        url: str,
        *,
        scheme: str,
        host: str,
        port: int,
        address: str,
        extra_headers: dict[str, str] | None = None,
    ) -> _FetchedResponse:
        """按已校验的 IP 发一次 GET(钉住地址防 DNS rebinding),按字节上限截断。"""

        pinned = _pin_target(url, scheme, host, port, address)
        headers = {"Host": pinned.host_header}
        if extra_headers:
            headers.update(extra_headers)
        async with self._client.stream(
            "GET",
            pinned.url,
            headers=headers,
            extensions=pinned.extensions,
        ) as response:
            content_type = response.headers.get("content-type", "")
            buffer = bytearray()
            truncated = False
            async for chunk in response.aiter_bytes():
                remaining = self._max_bytes - len(buffer)
                if remaining <= 0:
                    truncated = True
                    break
                if len(chunk) > remaining:
                    buffer += chunk[:remaining]
                    truncated = True
                    break
                buffer += chunk
            return _FetchedResponse(
                status=response.status_code,
                location=response.headers.get("location"),
                content_type=content_type,
                body=bytes(buffer),
                truncated=truncated,
                etag=response.headers.get("etag"),
                last_modified=response.headers.get("last-modified"),
            )


def _decode(body: bytes, content_type: str) -> str:
    """按 charset(缺省 utf-8)解码;非法字节用替换符,不抛异常。"""

    encoding = _charset(content_type) or "utf-8"
    try:
        return body.decode(encoding, errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")


def _body_hint(body: bytes, content_type: str) -> str:
    """把错误响应体压成一行短提示(截断,避免撑爆信封)。"""

    text = " ".join(_decode(body[:4096], content_type).split())
    return text[:ERROR_BODY_CHARS]
