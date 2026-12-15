"""fetch 礼貌抓取:robots.txt 解析/遵守/缓存与同 host 限速(零网络)。"""

from __future__ import annotations

import httpx
import pytest
from tool_service.services.executors.fetch import (
    FetchClient,
    FetchError,
    parse_robots,
    robots_allows,
)

PUBLIC_IP = "93.184.216.34"


async def _public_resolver(host: str, port: int) -> list[str]:
    return [PUBLIC_IP]


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def test_parse_robots_prefers_specific_group() -> None:
    text = (
        "User-agent: *\n"
        "Disallow: /\n"
        "\n"
        "User-agent: beauty-moon-tool-service\n"
        "Disallow: /private\n"
        "Allow: /private/ok\n"
    )
    rules = parse_robots(text)
    assert robots_allows(rules, "/public") is True
    assert robots_allows(rules, "/private/x") is False
    assert robots_allows(rules, "/private/ok") is True


def test_parse_robots_wildcard_group_and_empty_disallow() -> None:
    assert parse_robots("User-agent: *\nDisallow:\n") == []
    assert robots_allows(parse_robots("User-agent: *\nDisallow:\n"), "/any") is True
    rules = parse_robots("User-agent: *\nDisallow: /admin\n")
    assert robots_allows(rules, "/admin/users") is False
    assert robots_allows(rules, "/about") is True


def test_robots_longest_match_and_wildcard_patterns() -> None:
    rules = [  # type: ignore[list-item]
        (False, "/shop"),
        (True, "/shop/cart"),
        (False, "/tmp/*.log$"),
    ]
    assert robots_allows(rules, "/shop/item") is False
    assert robots_allows(rules, "/shop/cart/1") is True
    assert robots_allows(rules, "/tmp/a.log") is False
    assert robots_allows(rules, "/tmp/a.log.txt") is True
    # 同级长度 Allow 胜出
    assert robots_allows([(False, "/a"), (True, "/a")], "/a") is True


def _handler_with_robots(robots_body: bytes, robots_status: int = 200):
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(
                robots_status,
                content=robots_body,
                headers={"content-type": "text/plain"},
            )
        return httpx.Response(
            200, content=b"ok", headers={"content-type": "text/plain"}
        )

    return handler, calls


async def test_respect_robots_blocks_disallowed_path_and_caches() -> None:
    handler, calls = _handler_with_robots(b"User-agent: *\nDisallow: /private\n")
    client = FetchClient(
        transport=httpx.MockTransport(handler),
        resolver=_public_resolver,
        respect_robots=True,
    )
    try:
        with pytest.raises(FetchError) as excinfo:
            await client.get("https://example.com/private/page")
        assert excinfo.value.code == "tool.fetch_blocked"
        allowed = await client.get("https://example.com/public")
        assert allowed["text"] == "ok"
        # 同一 host 的 robots.txt 只抓一次;被禁止的路径不出站
        assert calls == ["/robots.txt", "/public"]
    finally:
        await client.aclose()


async def test_respect_robots_fail_open_when_robots_unavailable() -> None:
    handler, _ = _handler_with_robots(b"", robots_status=500)
    client = FetchClient(
        transport=httpx.MockTransport(handler),
        resolver=_public_resolver,
        respect_robots=True,
    )
    try:
        result = await client.get("https://example.com/private")
        assert result["text"] == "ok"
    finally:
        await client.aclose()


async def test_respect_robots_off_skips_robots_fetch() -> None:
    handler, calls = _handler_with_robots(b"User-agent: *\nDisallow: /\n")
    client = FetchClient(
        transport=httpx.MockTransport(handler),
        resolver=_public_resolver,
    )
    try:
        result = await client.get("https://example.com/private")
        assert result["text"] == "ok"
        assert "/robots.txt" not in calls
    finally:
        await client.aclose()


async def test_per_host_throttle_sleeps_between_requests() -> None:
    clock = _Clock()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=b"ok", headers={"content-type": "text/plain"}
        )

    client = FetchClient(
        transport=httpx.MockTransport(handler),
        resolver=_public_resolver,
        per_host_min_interval_seconds=1.0,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    try:
        await client.get("https://example.com/a")
        assert clock.slept == []
        await client.get("https://example.com/b")
        assert clock.slept == [1.0]
        await client.get("https://example.com/c")
        assert len(clock.slept) == 2
    finally:
        await client.aclose()


async def test_per_host_throttle_is_per_host() -> None:
    clock = _Clock()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=b"ok", headers={"content-type": "text/plain"}
        )

    async def resolver(host: str, port: int) -> list[str]:
        return [PUBLIC_IP]

    client = FetchClient(
        transport=httpx.MockTransport(handler),
        resolver=resolver,
        per_host_min_interval_seconds=1.0,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    try:
        await client.get("https://example.com/a")
        await client.get("https://other.example/b")
        assert clock.slept == []
    finally:
        await client.aclose()
