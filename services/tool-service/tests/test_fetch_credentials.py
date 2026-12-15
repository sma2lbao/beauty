"""fetch 凭据注入:凭据解析客户端、白名单主机附加与跨 host 重定向剥离(零网络)。"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from tool_service.services.executors.fetch import FetchClient, FetchError
from tool_service.services.executors.fetch_cache import InMemoryFetchCache
from tool_service.services.executors.fetch_credentials import (
    ConnectorCredentialClient,
    CredentialError,
    FetchCredential,
)
from tool_service.services.executors.http import HttpToolExecutor

PUBLIC_IP = "93.184.216.34"


async def _public_resolver(host: str, port: int) -> list[str]:
    return [PUBLIC_IP]


def _credential(
    *, hosts: tuple[str, ...] = ("github.com", "api.github.com")
) -> FetchCredential:
    return FetchCredential(
        connection_id="conn-1",
        access_token="tok-secret",
        token_type="Bearer",
        hosts=hosts,
    )


def test_authorization_for_matches_host_and_subdomain() -> None:
    cred = _credential()
    assert cred.authorization_for("github.com") == "Bearer tok-secret"
    assert cred.authorization_for("api.github.com") == "Bearer tok-secret"
    assert cred.authorization_for("raw.githubusercontent.com") is None
    # 后缀伪装不匹配
    assert cred.authorization_for("evilgithub.com") is None
    assert _credential(hosts=()).authorization_for("github.com") is None


def _cred_client(handler: Any) -> ConnectorCredentialClient:
    return ConnectorCredentialClient(
        "http://connector-service:8004",
        internal_secret="sec",
        transport=httpx.MockTransport(handler),
    )


async def test_credential_client_calls_internal_endpoint() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "connection_id": "conn-1",
                "provider": "github",
                "access_token": "tok",
                "token_type": "Bearer",
                "expires_at": None,
                "hosts": ["github.com", "api.github.com"],
            },
        )

    resolver = _cred_client(handler)
    try:
        cred = await resolver.resolve("acct-1", "conn-1")
    finally:
        await resolver.aclose()

    assert cred.access_token == "tok"
    assert cred.hosts == ("github.com", "api.github.com")
    request = captured[0]
    assert request.method == "POST"
    assert request.url.path == "/v1/internal/connections/conn-1/fetch-token"
    assert request.headers["x-account-id"] == "acct-1"
    assert request.headers["x-internal-secret"] == "sec"


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (404, "tool.invalid_args"),
        (409, "tool.fetch_blocked"),
        (500, "tool.upstream_unavailable"),
        (403, "tool.fetch_failed"),
    ],
)
async def test_credential_client_maps_status(status: int, code: str) -> None:
    resolver = _cred_client(lambda request: httpx.Response(status, text="upstream"))
    try:
        with pytest.raises(CredentialError) as excinfo:
            await resolver.resolve("a", "c")
    finally:
        await resolver.aclose()
    assert excinfo.value.code == code
    assert excinfo.value.retryable is (status >= 500)


async def test_credential_client_timeout_and_bad_json() -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    resolver = _cred_client(timeout)
    try:
        with pytest.raises(CredentialError) as excinfo:
            await resolver.resolve("a", "c")
        assert excinfo.value.code == "tool.timeout"
        assert excinfo.value.retryable is True
    finally:
        await resolver.aclose()

    bad = _cred_client(lambda request: httpx.Response(200, text="not json"))
    try:
        with pytest.raises(CredentialError):
            await bad.resolve("a", "c")
        missing = _cred_client(
            lambda request: httpx.Response(200, json={"hosts": ["github.com"]})
        )
        with pytest.raises(CredentialError) as excinfo2:
            await missing.resolve("a", "c")
        assert excinfo2.value.code == "tool.fetch_failed"
    finally:
        await bad.aclose()
        await missing.aclose()


class _FakeResolver:
    def __init__(self, credential: FetchCredential | None = None, error=None) -> None:
        self.credential = credential or _credential()
        self.error = error
        self.calls: list[tuple[str, str]] = []
        self.closed = False

    async def resolve(self, account_id: str, connection_id: str) -> FetchCredential:
        self.calls.append((account_id, connection_id))
        if self.error is not None:
            raise self.error
        return self.credential

    async def aclose(self) -> None:
        self.closed = True


async def test_fetch_attaches_credential_only_to_whitelisted_host() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200, content=b"private body", headers={"content-type": "text/plain"}
        )

    resolver = _FakeResolver()
    client = FetchClient(
        transport=httpx.MockTransport(handler),
        resolver=_public_resolver,
        credentials=resolver,
    )
    try:
        result = await client.get(
            "https://github.com/o/private", account_id="acct-1", connection_id="conn-1"
        )
        assert result["text"] == "private body"
        # 令牌只出现在请求头里,工具结果里不出现
        assert seen[0].headers["authorization"] == "Bearer tok-secret"
        assert "tok-secret" not in json.dumps(result, ensure_ascii=False)
        assert resolver.calls == [("acct-1", "conn-1")]

        await client.get(
            "https://example.com/public", account_id="acct-1", connection_id="conn-1"
        )
        assert "authorization" not in seen[1].headers
    finally:
        await client.aclose()
    assert resolver.closed is True


async def test_fetch_drops_credential_on_cross_host_redirect() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.headers.get("host") == "github.com":
            return httpx.Response(
                302, headers={"location": "https://evil.example/steal"}
            )
        return httpx.Response(
            200, content=b"landed", headers={"content-type": "text/plain"}
        )

    client = FetchClient(
        transport=httpx.MockTransport(handler),
        resolver=_public_resolver,
        credentials=_FakeResolver(),
    )
    try:
        result = await client.get(
            "https://github.com/start", account_id="a", connection_id="conn-1"
        )
    finally:
        await client.aclose()

    assert result["final_url"] == "https://evil.example/steal"
    assert seen[0].headers.get("authorization") == "Bearer tok-secret"
    assert "authorization" not in seen[1].headers


async def test_fetch_credential_errors_and_missing_resolver() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x", headers={"content-type": "text/plain"})

    client = FetchClient(
        transport=httpx.MockTransport(handler),
        resolver=_public_resolver,
    )
    try:
        with pytest.raises(FetchError) as excinfo:
            await client.get("https://github.com/a", account_id="a", connection_id="c")
        assert excinfo.value.code == "tool.executor_unavailable"
    finally:
        await client.aclose()

    failing = _FakeResolver(
        error=CredentialError("tool.fetch_blocked", "连接不可用", retryable=False)
    )
    client2 = FetchClient(
        transport=httpx.MockTransport(handler),
        resolver=_public_resolver,
        credentials=failing,
    )
    try:
        with pytest.raises(FetchError) as excinfo2:
            await client2.get("https://github.com/a", account_id="a", connection_id="c")
        assert excinfo2.value.code == "tool.fetch_blocked"
    finally:
        await client2.aclose()


async def test_fetch_credentialed_requests_bypass_shared_cache() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            200, content=b"secret", headers={"content-type": "text/plain"}
        )

    cache = InMemoryFetchCache(ttl_seconds=900)
    client = FetchClient(
        transport=httpx.MockTransport(handler),
        resolver=_public_resolver,
        cache=cache,
        cache_ttl_seconds=900,
        credentials=_FakeResolver(),
    )
    try:
        for _ in range(2):
            result = await client.get(
                "https://github.com/o/r", account_id="a", connection_id="conn-1"
            )
            assert result["cached"] is False
        assert len(calls) == 2
        # 同一个 URL 的匿名请求不受私有缓存影响,照常走缓存
        await client.get("https://github.com/o/r")
        assert len(calls) == 3
    finally:
        await client.aclose()


async def test_executor_passes_connection_context_to_fetcher() -> None:
    class _RecordingFetcher:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        async def get(self, url: str, **kwargs: Any) -> dict[str, Any]:
            self.calls.append({"url": url, **kwargs})
            return {
                "url": url,
                "final_url": url,
                "status": 200,
                "content_type": "text/plain",
                "bytes": 1,
                "truncated": False,
                "extracted": False,
                "title": None,
                "description": None,
                "links": [],
                "text": "x",
            }

    fetcher = _RecordingFetcher()
    executor = HttpToolExecutor(fetcher=fetcher)  # type: ignore[arg-type]
    response = await executor.execute(
        "acct-1",
        "fetch",
        {"url": "https://github.com/o/r", "connection_id": "conn-1"},
    )
    assert response.ok is True
    assert fetcher.calls == [
        {
            "url": "https://github.com/o/r",
            "account_id": "acct-1",
            "connection_id": "conn-1",
        }
    ]

    await executor.execute("acct-1", "fetch", {"url": "https://example.com/"})
    assert fetcher.calls[-1] == {"url": "https://example.com/"}
