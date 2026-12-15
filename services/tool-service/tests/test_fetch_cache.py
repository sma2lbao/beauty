"""fetch 缓存(TTL/ETag 304/LRU/Redis)与 IP 绑定(防 DNS rebinding)测试。

全部零网络:抓取走 httpx.MockTransport,缓存用注入时钟的进程内实现或
假 Redis 客户端;IP 绑定断言「URL 指向校验过的 IP、Host 与 SNI 仍是原主机」。
"""

from __future__ import annotations

import json

import httpx
import pytest
from tool_service.services.executors.fetch import FetchClient, FetchError
from tool_service.services.executors.fetch_cache import (
    REVALIDATE_GRACE_SECONDS,
    InMemoryFetchCache,
    RedisFetchCache,
    build_fetch_cache,
    cache_key,
    is_fresh,
)

PUBLIC_IP = "93.184.216.34"
OTHER_IP = "93.184.216.35"


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def _public_resolver(host: str, port: int) -> list[str]:
    if host == "other.example":
        return [OTHER_IP]
    return [PUBLIC_IP]


def _client(handler, *, resolver=_public_resolver, cache=None, **kwargs) -> FetchClient:
    return FetchClient(
        transport=httpx.MockTransport(handler),
        resolver=resolver,
        cache=cache,
        **kwargs,
    )


class _CountingHandler:
    def __init__(self, responder) -> None:
        self.calls: list[httpx.Request] = []
        self._responder = responder

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        return self._responder(request)


async def test_cache_hits_within_ttl_without_network() -> None:
    handler = _CountingHandler(
        lambda request: httpx.Response(
            200, content=b"hello", headers={"content-type": "text/plain"}
        )
    )
    clock = _Clock()
    cache = InMemoryFetchCache(ttl_seconds=900, clock=clock)
    client = _client(handler, cache=cache, cache_ttl_seconds=900, clock=clock)
    try:
        first = await client.get("https://example.com/a")
        assert first["cached"] is False
        clock.now += 100
        second = await client.get("https://example.com/a")
        assert second["cached"] is True
        assert second["text"] == "hello"
        assert len(handler.calls) == 1
    finally:
        await client.aclose()


async def test_cache_expired_refetches() -> None:
    handler = _CountingHandler(
        lambda request: httpx.Response(
            200, content=b"v2", headers={"content-type": "text/plain"}
        )
    )
    clock = _Clock()
    cache = InMemoryFetchCache(ttl_seconds=900, clock=clock)
    client = _client(handler, cache=cache, cache_ttl_seconds=900, clock=clock)
    try:
        await client.get("https://example.com/exp")
        clock.now += 901
        result = await client.get("https://example.com/exp")
        assert result["cached"] is False
        assert result["text"] == "v2"
        assert len(handler.calls) == 2
    finally:
        await client.aclose()


async def test_cache_revalidates_with_etag_and_reuses_body_on_304() -> None:
    etag = '"v1"'

    def responder(request: httpx.Request) -> httpx.Response:
        if request.headers.get("if-none-match") == etag:
            return httpx.Response(304, headers={"etag": etag})
        return httpx.Response(
            200,
            content=b"cached body",
            headers={"content-type": "text/plain", "etag": etag},
        )

    handler = _CountingHandler(responder)
    clock = _Clock()
    cache = InMemoryFetchCache(ttl_seconds=900, clock=clock)
    client = _client(handler, cache=cache, cache_ttl_seconds=900, clock=clock)
    url = "https://example.com/etag"
    try:
        await client.get(url)
        assert len(handler.calls) == 1
        clock.now += 950  # 过期但在宽限期内
        revalidated = await client.get(url)
        assert revalidated["cached"] is True
        assert revalidated["text"] == "cached body"
        assert len(handler.calls) == 2
        assert handler.calls[1].headers.get("if-none-match") == etag
        # 304 后刷新了 stored_at:再取一次不再出网
        again = await client.get(url)
        assert again["cached"] is True
        assert len(handler.calls) == 2
    finally:
        await client.aclose()


async def test_cache_revalidates_with_last_modified() -> None:
    last_modified = "Wed, 21 Oct 2015 07:28:00 GMT"

    def responder(request: httpx.Request) -> httpx.Response:
        if request.headers.get("if-modified-since") == last_modified:
            return httpx.Response(304, headers={"last-modified": last_modified})
        return httpx.Response(
            200,
            content=b"lm body",
            headers={"content-type": "text/plain", "last-modified": last_modified},
        )

    handler = _CountingHandler(responder)
    clock = _Clock()
    cache = InMemoryFetchCache(ttl_seconds=10, clock=clock)
    client = _client(handler, cache=cache, cache_ttl_seconds=10, clock=clock)
    try:
        await client.get("https://example.com/lm")
        clock.now += 20
        result = await client.get("https://example.com/lm")
        assert result["cached"] is True
        assert handler.calls[1].headers.get("if-modified-since") == last_modified
    finally:
        await client.aclose()


async def test_cache_does_not_store_errors() -> None:
    handler = _CountingHandler(
        lambda request: httpx.Response(
            404, content=b"nope", headers={"content-type": "text/plain"}
        )
    )
    cache = InMemoryFetchCache(ttl_seconds=900)
    client = _client(handler, cache=cache, cache_ttl_seconds=900)
    try:
        for _ in range(2):
            with pytest.raises(FetchError):
                await client.get("https://example.com/missing")
        assert len(handler.calls) == 2
    finally:
        await client.aclose()


async def test_cache_ttl_zero_disables_cache() -> None:
    assert build_fetch_cache(redis_url=None, ttl_seconds=0) is None
    handler = _CountingHandler(
        lambda request: httpx.Response(
            200, content=b"x", headers={"content-type": "text/plain"}
        )
    )
    cache = InMemoryFetchCache(ttl_seconds=900)
    client = _client(handler, cache=cache, cache_ttl_seconds=0)
    try:
        await client.get("https://example.com/no-cache")
        await client.get("https://example.com/no-cache")
        assert len(handler.calls) == 2
    finally:
        await client.aclose()


async def test_in_memory_cache_lru_eviction() -> None:
    clock = _Clock()
    cache = InMemoryFetchCache(max_entries=2, ttl_seconds=900, clock=clock)
    for key in ("a", "b"):
        await cache.set(key, {"payload": {}, "stored_at": clock.now})
    await cache.get("a")  # 访问让 a 变成最近使用
    await cache.set("c", {"payload": {}, "stored_at": clock.now})
    assert await cache.get("b") is None
    assert await cache.get("a") is not None
    assert await cache.get("c") is not None


async def test_in_memory_cache_drops_entries_past_grace() -> None:
    clock = _Clock()
    cache = InMemoryFetchCache(ttl_seconds=10, clock=clock)
    await cache.set("k", {"payload": {"text": "x"}, "stored_at": clock.now})
    clock.now += 10 + REVALIDATE_GRACE_SECONDS + 1
    assert await cache.get("k") is None


def test_is_fresh_and_cache_key() -> None:
    entry = {"payload": {}, "stored_at": 100.0}
    assert is_fresh(entry, now=150.0, ttl_seconds=900) is True
    assert is_fresh(entry, now=1001.0, ttl_seconds=900) is False
    assert is_fresh({"stored_at": "bad"}, now=1.0, ttl_seconds=10) is False
    assert is_fresh(entry, now=1.0, ttl_seconds=0) is False
    assert cache_key("https://example.com/a") != cache_key("https://example.com/b")
    assert len(cache_key("https://example.com/a")) == 64


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}
        self.closed = False
        self.fail_get = False

    async def get(self, key: str) -> str | None:
        if self.fail_get:
            raise RuntimeError("redis down")
        return self.store.get(key)

    async def setex(self, key: str, ttl: int, value: str) -> None:
        self.store[key] = value
        self.ttls[key] = ttl

    async def aclose(self) -> None:
        self.closed = True


async def test_redis_cache_roundtrip_and_grace_ttl() -> None:
    fake = _FakeRedis()
    cache = RedisFetchCache(fake, ttl_seconds=900)  # type: ignore[arg-type]
    entry = {"payload": {"text": "x"}, "stored_at": 1.0}
    await cache.set("k1", entry)
    assert fake.ttls["tool:fetch:cache:k1"] == 900 + REVALIDATE_GRACE_SECONDS
    assert json.loads(fake.store["tool:fetch:cache:k1"])["payload"]["text"] == "x"
    assert await cache.get("k1") == entry
    await cache.aclose()
    assert fake.closed is True


async def test_redis_cache_degrades_on_failure_and_bad_json() -> None:
    fake = _FakeRedis()
    fake.store["tool:fetch:cache:bad"] = "not-json"
    cache = RedisFetchCache(fake, ttl_seconds=900)  # type: ignore[arg-type]
    assert await cache.get("bad") is None
    fake.fail_get = True
    assert await cache.get("k") is None


async def test_fetch_pins_validated_ip_with_host_and_sni() -> None:
    handler = _CountingHandler(
        lambda request: httpx.Response(
            200, content=b"ok", headers={"content-type": "text/plain"}
        )
    )
    client = _client(handler)
    try:
        result = await client.get("https://example.com/page?x=1#frag")
    finally:
        await client.aclose()

    assert result["final_url"] == "https://example.com/page?x=1#frag"
    request = handler.calls[0]
    # 连接目标是被校验的 IP,而不是主机名(关闭校验后再次解析的 TOCTOU)
    assert request.url.host == PUBLIC_IP
    assert request.url.path == "/page"
    assert request.url.query == b"x=1"
    assert request.headers["host"] == "example.com"
    assert request.extensions.get("sni_hostname") == "example.com"


async def test_fetch_pins_each_redirect_hop() -> None:
    def responder(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/start":
            return httpx.Response(
                302, headers={"location": "https://other.example/final"}
            )
        return httpx.Response(
            200, content=b"landed", headers={"content-type": "text/plain"}
        )

    handler = _CountingHandler(responder)
    client = _client(handler)
    try:
        result = await client.get("https://example.com/start")
    finally:
        await client.aclose()

    assert result["final_url"] == "https://other.example/final"
    assert result["text"] == "landed"
    assert handler.calls[0].url.host == PUBLIC_IP
    assert handler.calls[1].url.host == OTHER_IP
    assert handler.calls[1].headers["host"] == "other.example"
    assert handler.calls[1].extensions.get("sni_hostname") == "other.example"


async def test_fetch_pin_keeps_non_default_port() -> None:
    handler = _CountingHandler(
        lambda request: httpx.Response(
            200, content=b"p", headers={"content-type": "text/plain"}
        )
    )
    client = _client(handler)
    try:
        await client.get("http://example.com:8080/path")
    finally:
        await client.aclose()

    request = handler.calls[0]
    assert request.url.host == PUBLIC_IP
    assert str(request.url).startswith(f"http://{PUBLIC_IP}:8080/path")
    assert request.headers["host"] == "example.com:8080"
    assert "sni_hostname" not in request.extensions
