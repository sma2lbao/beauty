"""通用运行时 + 博客 provider：协议、鉴权、scope 与工具行为。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import httpx2
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

from tests.conftest import Upstream


@asynccontextmanager
async def _http_client(app: Any) -> AsyncIterator[httpx.AsyncClient]:
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        yield client


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json, text/event-stream",
    }


async def _rpc(
    client: httpx.AsyncClient,
    token: str,
    method: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    response = await client.post(
        "/mcp/blog",
        headers=_headers(token),
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
    )
    assert response.status_code == 200, response.text
    if response.headers["content-type"].startswith("text/event-stream"):
        payload = response.text.split("data: ", 1)[1].split("\n", 1)[0]
        return httpx.Response(200, content=payload.encode()).json()
    return response.json()


async def _tool_names(client: httpx.AsyncClient, token: str) -> list[str]:
    body = await _rpc(client, token, "tools/list")
    return [tool["name"] for tool in body["result"]["tools"]]


def test_metadata_and_401_challenge(app: Any) -> None:
    async def run() -> None:
        async with _http_client(app) as client:
            metadata = await client.get(
                "/.well-known/oauth-protected-resource/api/mcp/blog"
            )
            assert metadata.status_code == 200
            body = metadata.json()
            assert body["resource"] == "http://testserver/api/mcp/blog"
            assert body["authorization_servers"] == ["http://auth"]
            assert body["scopes_supported"] == ["mcp:tools:read", "mcp:tools:call"]

            response = await client.post(
                "/mcp/blog",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            assert response.status_code == 401
            challenge = response.headers["www-authenticate"]
            assert "resource_metadata=" in challenge
            assert "/.well-known/oauth-protected-resource/api/mcp/blog" in challenge

    asyncio.run(run())


def test_reader_sees_only_read_tools_and_cannot_write(app: Any) -> None:
    async def run() -> None:
        async with _http_client(app) as client:
            names = await _tool_names(client, "bm_live_reader")
            assert "list_posts" in names
            assert "create_post" not in names
            assert "list_revisions" not in names

            body = await _rpc(
                client,
                "bm_live_reader",
                "tools/call",
                {"name": "create_post", "arguments": {"slug": "new"}},
            )
        assert body["result"]["isError"] is True
        assert "权限不足" in body["result"]["content"][0]["text"]

    asyncio.run(run())


def test_admin_sees_all_tools_and_destructive_annotation(app: Any) -> None:
    async def run() -> None:
        async with _http_client(app) as client:
            body = await _rpc(client, "bm_live_admin", "tools/list")
        tools = {tool["name"]: tool for tool in body["result"]["tools"]}
        assert len(tools) == 19
        assert tools["delete_post"]["annotations"]["destructiveHint"] is True
        assert tools["publish_post"]["annotations"]["idempotentHint"] is True
        assert "outputSchema" in tools["list_posts"]

    asyncio.run(run())


def test_call_only_token_does_not_see_read_tools(app: Any) -> None:
    async def run() -> None:
        async with _http_client(app) as client:
            names = await _tool_names(client, "bm_live_writer")
            assert "list_posts" not in names
            assert "create_post" in names

    asyncio.run(run())


def test_admin_read_returns_structured_content(app: Any) -> None:
    async def run() -> None:
        async with _http_client(app) as client:
            body = await _rpc(
                client,
                "bm_live_admin",
                "tools/call",
                {"name": "list_posts", "arguments": {"limit": 5}},
            )
        result = body["result"]
        assert result["isError"] is False
        assert result["structuredContent"]["data"]["items"][0]["slug"] == "hello"

    asyncio.run(run())


def test_admin_write_forwards_internal_identity_and_maps_conflict(
    app: Any, upstream: Upstream
) -> None:
    async def run() -> None:
        async with _http_client(app) as client:
            created = await _rpc(
                client,
                "bm_live_admin",
                "tools/call",
                {
                    "name": "create_post",
                    "arguments": {
                        "slug": "new",
                        "title": "New",
                        "description": "desc",
                        "date": "2026-12-16",
                        "tags": ["ts"],
                        "content": "# hi",
                    },
                },
            )
            assert created["result"]["structuredContent"]["data"]["version"] == 1
            admin_request = next(
                request
                for request in upstream.requests
                if request.url.path == "/v1/blog/admin/posts"
            )
            assert admin_request.headers["x-internal-secret"] == "blog-secret"
            assert admin_request.headers["x-account-id"] == "a1"

            conflict = await _rpc(
                client,
                "bm_live_admin",
                "tools/call",
                {
                    "name": "update_post",
                    "arguments": {
                        "slug": "hello",
                        "expected_version": 3,
                        "title": "Changed",
                    },
                },
            )
        assert conflict["result"]["isError"] is True
        assert "current_version=7" in conflict["result"]["content"][0]["text"]

    asyncio.run(run())


def test_oauth_introspection_token_works(app: Any) -> None:
    async def run() -> None:
        async with _http_client(app) as client:
            names = await _tool_names(client, "oauth-reader")
            assert "list_posts" in names
            assert "create_post" not in names

    asyncio.run(run())


def test_guide_taxonomy_and_missing_post(app: Any) -> None:
    async def run() -> None:
        async with _http_client(app) as client:
            guide = await _rpc(
                client,
                "bm_live_reader",
                "tools/call",
                {"name": "guide", "arguments": {}},
            )
            assert "博客 MCP 操作指引" in guide["result"]["structuredContent"]["text"]

            taxonomy = await _rpc(
                client,
                "bm_live_reader",
                "tools/call",
                {"name": "list_taxonomy", "arguments": {}},
            )
            data = taxonomy["result"]["structuredContent"]["data"]
            assert data["tags"] == ["ts"]
            assert data["archive"] == [{"year": 2026}]

            missing = await _rpc(
                client,
                "bm_live_reader",
                "tools/call",
                {"name": "get_post", "arguments": {"slug": "missing"}},
            )
            assert missing["result"]["isError"] is True
            assert "文章不存在" in missing["result"]["content"][0]["text"]

    asyncio.run(run())


def test_admin_revisions_delete_confirmation_and_upload(app: Any) -> None:
    async def run() -> None:
        async with _http_client(app) as client:
            revisions = await _rpc(
                client,
                "bm_live_admin",
                "tools/call",
                {"name": "list_revisions", "arguments": {"slug": "hello"}},
            )
            assert (
                revisions["result"]["structuredContent"]["data"]["items"][0]["version"]
                == 7
            )

            bad_delete = await _rpc(
                client,
                "bm_live_admin",
                "tools/call",
                {
                    "name": "delete_post",
                    "arguments": {
                        "slug": "hello",
                        "expected_version": 7,
                        "confirm_slug": "other",
                    },
                },
            )
            assert bad_delete["result"]["isError"] is True
            assert "confirm_slug" in bad_delete["result"]["content"][0]["text"]

            uploaded = await _rpc(
                client,
                "bm_live_admin",
                "tools/call",
                {
                    "name": "upload_image",
                    "arguments": {
                        "content_type": "image/png",
                        "content_base64": "aGVsbG8=",
                    },
                },
            )
            assert uploaded["result"]["structuredContent"]["data"]["url"].endswith(
                "a.png"
            )

    asyncio.run(run())


def test_invalid_token_and_unknown_tool(app: Any) -> None:
    async def run() -> None:
        async with _http_client(app) as client:
            invalid = await client.post(
                "/mcp/blog",
                headers=_headers("bm_live_unknown"),
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            assert invalid.status_code == 401

            unknown = await _rpc(
                client,
                "bm_live_admin",
                "tools/call",
                {"name": "does_not_exist", "arguments": {}},
            )
            assert unknown["result"]["isError"] is True

    asyncio.run(run())


def test_official_sdk_client_initializes_and_calls(app: Any) -> None:
    async def run() -> None:
        async with (
            app.router.lifespan_context(app),
            httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app),
                base_url="http://testserver",
                headers=_headers("bm_live_admin"),
            ) as client,
            streamable_http_client(
                "http://testserver/mcp/blog", http_client=client
            ) as streams,
        ):
            read, write, *_ = streams
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                assert init.server_info.name == "blog"
                tools = await session.list_tools()
                assert len(tools.tools) == 19
                result = await session.call_tool("list_posts", {"limit": 2})
                assert result.is_error is False
                assert result.structured_content["data"]["items"][0]["slug"] == "hello"
                resource = await session.read_resource("blog://posts/hello")
                assert "# hi" in resource.contents[0].text

    asyncio.run(run())
