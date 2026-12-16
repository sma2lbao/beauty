"""MCP 透明代理：只转发，不解析协议、不在网关鉴权。"""

from __future__ import annotations

import httpx
import pytest
from api_gateway.main import create_app
from fastapi.testclient import TestClient

from tests.conftest import handler, settings


def _client() -> TestClient:
    app = create_app(
        settings(mcp_service_base_url="http://mcp", rate_limit_per_minute=1000),
        transport=httpx.MockTransport(handler),
    )
    return TestClient(app)


def test_post_is_forwarded_with_bearer_and_protocol_header() -> None:
    with _client() as client:
        response = client.post(
            "/api/mcp/blog?trace=1",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={
                "Authorization": "Bearer bm_live_test",
                "MCP-Protocol-Version": "2025-11-25",
                "Accept": "application/json, text/event-stream",
            },
        )
    assert response.status_code == 200
    assert response.headers["mcp-protocol-version"] == "2025-11-25"
    assert response.json()["path"] == "/mcp/blog"
    assert response.json()["method"] == "POST"
    assert response.json()["authorization"] == "Bearer bm_live_test"
    assert response.json()["protocol"] == "2025-11-25"


def test_get_and_delete_are_forwarded_without_gateway_auth() -> None:
    with _client() as client:
        get_response = client.get("/api/mcp/blog")
        delete_response = client.delete("/api/mcp/blog")
    assert get_response.status_code == 200
    assert delete_response.status_code == 200
    assert get_response.json()["method"] == "GET"
    assert delete_response.json()["method"] == "DELETE"


def test_resource_metadata_is_forwarded_to_mcp_service() -> None:
    with _client() as client:
        response = client.get("/.well-known/oauth-protected-resource/api/mcp/blog")
    assert response.status_code == 200
    assert response.json()["resource"].endswith("/api/mcp/blog")


def test_authorization_server_metadata_is_forwarded_to_account() -> None:
    with _client() as client:
        response = client.get("/.well-known/oauth-authorization-server")
    assert response.status_code == 200
    assert response.json()["issuer"] == "https://api.beautymoon.cn"


@pytest.mark.parametrize("method", ["POST", "GET", "DELETE"])
def test_upstream_failure_returns_502(method: str) -> None:
    def failing(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    app = create_app(
        settings(mcp_service_base_url="http://mcp", rate_limit_per_minute=1000),
        transport=httpx.MockTransport(failing),
    )
    with TestClient(app) as client:
        response = client.request(method, "/api/mcp/blog")
    assert response.status_code == 502
    assert response.json()["code"] == "mcp.upstream_unavailable"
