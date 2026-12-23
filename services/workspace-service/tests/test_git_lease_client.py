"""workspace -> connector 内部 Git 租约 HTTP 客户端。"""

from __future__ import annotations

import httpx
import pytest
from common.errors import UpstreamError
from workspace_service.core.config import Settings
from workspace_service.services.git_lease import HttpGitLeaseClient, LeaseHttpError


def _settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "connector_base_url": "http://connector.test",
        "connector_internal_secret": "s3cret",
    }
    values.update(overrides)
    return Settings(_env_file=None, env="dev", **values)


async def test_http_lease_parses_response_and_headers() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "provider": "github",
                "repository": "octo/hello",
                "remote_url": "https://github.com/octo/hello.git",
                "username": "x-access-token",
                "password": "ghu_test",
                "resolved_commit": "a" * 40,
                "branch": "main",
                "base_commit": "a" * 40,
                "fetch_refs": ["main"],
                "hosts": ["github.com"],
                "expires_at": "2026-12-23T00:00:00Z",
            },
        )

    client = HttpGitLeaseClient(_settings(), transport=httpx.MockTransport(handler))
    try:
        lease = await client.lease(
            "t-1",
            provider="github",
            repository="octo/hello",
            ref="main",
            ttl_seconds=300,
        )
    finally:
        await client.aclose()
    assert lease.password == "ghu_test"
    assert lease.resolved_commit == "a" * 40
    assert lease.password not in repr(lease)
    assert seen[0].headers["X-Internal-Secret"] == "s3cret"
    assert seen[0].headers["X-Account-Id"] == "t-1"


async def test_http_lease_errors_are_mapped() -> None:
    no_secret = HttpGitLeaseClient(_settings(connector_internal_secret=""))
    with pytest.raises(UpstreamError) as excinfo:
        await no_secret.lease(
            "t-1",
            provider="github",
            repository="octo/hello",
            ref=None,
            ttl_seconds=300,
        )
    await no_secret.aclose()
    assert excinfo.value.code == "connector.internal_secret_missing"

    def not_found(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(404, json={"code": "connector.connection_missing"})

    client = HttpGitLeaseClient(_settings(), transport=httpx.MockTransport(not_found))
    with pytest.raises(LeaseHttpError) as raised:
        await client.lease(
            "t-1",
            provider="github",
            repository="octo/hello",
            ref=None,
            ttl_seconds=300,
        )
    await client.aclose()
    assert raised.value.code == "connector.connection_missing"
    assert raised.value.status == 404


async def test_http_lease_network_error() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    client = HttpGitLeaseClient(_settings(), transport=httpx.MockTransport(down))
    with pytest.raises(UpstreamError) as excinfo:
        await client.lease(
            "t-1",
            provider="github",
            repository="octo/hello",
            ref=None,
            ttl_seconds=300,
        )
    await client.aclose()
    assert excinfo.value.code == "workspace.repo_lease_unavailable"


async def test_http_lease_non_json_error() -> None:
    def bad(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(503, text="not-json")

    client = HttpGitLeaseClient(_settings(), transport=httpx.MockTransport(bad))
    with pytest.raises(LeaseHttpError) as raised:
        await client.lease(
            "t-1",
            provider="github",
            repository="octo/hello",
            ref=None,
            ttl_seconds=300,
        )
    await client.aclose()
    assert raised.value.status == 503
    assert raised.value.code == "workspace.repo_lease_failed"
