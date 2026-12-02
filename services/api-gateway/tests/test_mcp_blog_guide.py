"""博客 MCP 指引面:initialize/server/discover 的 instructions 与 guide 工具。

与 test_mcp_blog.py 拆开,避免单文件越过体量 ratchet 的 600 行基线;
这里的桩只覆盖鉴权,guide 是静态文本,不需要 blog-service。
"""

from __future__ import annotations

import json

import httpx
import pytest
from api_gateway.main import create_app
from fastapi.testclient import TestClient

from tests.conftest import settings

PROTOCOL_HEADER = "MCP-Protocol-Version"
STATELESS = "2026-07-28"
SCOPES = ["mcp:tools:read", "mcp:tools:call", "artifacts:read"]


def _handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/v1/api-keys/verify":
        body = json.loads(request.content)
        if body.get("key") == "bm_live_reader":
            return httpx.Response(
                200,
                json={
                    "account_id": "reader-account",
                    "api_key_id": "key-1",
                    "scopes": SCOPES,
                    "role": "user",
                },
            )
        return httpx.Response(401, json={"code": "account.key_invalid"})
    return httpx.Response(404, json={"code": "not_found"})


@pytest.fixture()
def client() -> TestClient:
    app = create_app(
        settings(blog_base_url="http://blog", blog_internal_secret="blog-secret"),
        transport=httpx.MockTransport(_handler),
    )
    with TestClient(app) as test_client:
        yield test_client


def rpc(
    client: TestClient,
    method: str,
    params: dict | None = None,
    *,
    version: str | None = None,
) -> httpx.Response:
    headers = {"X-API-Key": "bm_live_reader"}
    if version:
        headers[PROTOCOL_HEADER] = version
    return client.post(
        "/api/mcp/blog",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        headers=headers,
    )


def result(response: httpx.Response) -> dict:
    assert response.status_code == 200, response.text
    return response.json()["result"]


def test_initialize_and_discover_carry_instructions(client: TestClient) -> None:
    legacy = result(rpc(client, "initialize"))
    assert "mcp__blog__guide" in legacy["instructions"]

    stateless = result(rpc(client, "initialize", version=STATELESS))
    assert stateless["instructions"] == legacy["instructions"]

    discover = result(rpc(client, "server/discover", version=STATELESS))
    assert discover["instructions"] == legacy["instructions"]
    assert "已发布" in discover["instructions"]


def test_guide_tool_returns_operations_manual(client: TestClient) -> None:
    # 普通账号(role=user)也能取指引:它只是静态文本,不碰 blog-service
    payload = result(
        rpc(client, "tools/call", {"name": "mcp__blog__guide", "arguments": {}})
    )
    assert payload["isError"] is False
    text = payload["content"][0]["text"]
    assert text.startswith("# 博客 MCP 操作指引")
    for keyword in (
        "expected_version",
        "list_revisions",
        "delete_post",
        "create_preview_link",
        "isError",
    ):
        assert keyword in text
