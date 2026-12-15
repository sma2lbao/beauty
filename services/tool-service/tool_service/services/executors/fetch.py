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
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin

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
from tool_service.services.executors.fetch_decode import (
    TEXT_CONTENT_TYPES,
    body_hint,
    decode_text,
    is_text,
)
from tool_service.services.executors.fetch_extract import (
    ExtractedPage,
    extract_html,
    extract_pdf,
    is_html_content,
    is_pdf_content,
)
from tool_service.services.executors.fetch_policy import (
    ALLOWED_SCHEMES,
    ROBOTS_MAX_BYTES,
    USER_AGENT,
    FetchError,
    FetchPolicy,
    Resolver,
    conditional_headers,
    default_resolver,
    is_public_address,
    parse_robots,
    parse_target,
    pin_target,
    robots_allows,
)

__all__ = [
    "ALLOWED_SCHEMES",
    "FetchClient",
    "FetchError",
    "conditional_headers",
    "DEFAULT_FETCH_MAX_BYTES",
    "DEFAULT_FETCH_MAX_REDIRECTS",
    "DEFAULT_FETCH_TIMEOUT_SECONDS",
    "MAX_FETCH_TEXT_CHARS",
    "TEXT_CONTENT_TYPES",
    "USER_AGENT",
    "is_public_address",
    "parse_robots",
    "parse_target",
    "robots_allows",
]

#: 结果文本上限(低于 MAX_TOOL_CHARS=25000,给信封字段留余量)。
MAX_FETCH_TEXT_CHARS = 20_000
#: 单次抓取字节上限(超出截断并标记 truncated,不报错)。
DEFAULT_FETCH_MAX_BYTES = 1024 * 1024
#: 默认超时;实际请求超时由 descriptor.timeout_seconds 与执行编排兜底。
DEFAULT_FETCH_TIMEOUT_SECONDS = 15.0
#: 默认最多跟随的重定向跳数。
DEFAULT_FETCH_MAX_REDIRECTS = 3
#: 重定向状态码。
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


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
        self._policy = FetchPolicy(
            robots_enabled=respect_robots,
            host_interval=per_host_min_interval_seconds,
            monotonic=monotonic,
            sleep=sleep,
        )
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

    async def _fetch_robots_body(
        self, scheme: str, host: str, port: int, address: str
    ) -> tuple[int, bytes]:
        """按已校验 IP 抓 robots.txt;取不到/非 200/异常返回空(放行)。"""
        url = f"{scheme}://{host}:{port}/robots.txt"
        pinned = pin_target(url, scheme, host, port, address)
        try:
            async with self._client.stream(
                "GET",
                pinned.url,
                headers={"Host": pinned.host_header},
                extensions=pinned.extensions,
                timeout=min(self._timeout_seconds, 5.0),
            ) as response:
                if response.status_code != 200:
                    return response.status_code, b""
                buffer = bytearray()
                async for chunk in response.aiter_bytes():
                    buffer += chunk[: max(0, ROBOTS_MAX_BYTES - len(buffer))]
                    if len(buffer) >= ROBOTS_MAX_BYTES:
                        break
        except Exception:  # noqa: BLE001 - robots 不可得按放行处理
            return 0, b""
        return response.status_code, bytes(buffer)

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
        validators = conditional_headers(entry)
        target = url
        response: _FetchedResponse | None = None
        for hop in range(self._max_redirects + 1):
            scheme, host, port = parse_target(target)
            addresses = await self._check_public(host, port)
            await self._policy.check_robots(
                target, scheme, host, port, addresses[0], self._fetch_robots_body
            )
            await self._policy.throttle(host, port)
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
                hint=body_hint(body, content_type),
            )
        if 400 <= status < 500:
            raise FetchError(
                "tool.fetch_failed",
                f"目标返回 {status}",
                hint=body_hint(body, content_type),
            )
        if status >= 500:
            raise FetchError(
                "tool.fetch_failed",
                f"目标返回 {status}",
                hint=body_hint(body, content_type),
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
            if not is_text(content_type):
                raise FetchError(
                    "tool.unsupported_content",
                    "目标不是文本内容("
                    f"{content_type.split(';')[0].strip() or '未知类型'})",
                    hint=(
                        "fetch 只读文本(HTML/JSON/XML/Markdown/纯文本),"
                        "不下载图片与二进制"
                    ),
                )
            text = decode_text(body, content_type)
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

        pinned = pin_target(url, scheme, host, port, address)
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
