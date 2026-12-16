"""出站 MCP 执行面切到 connector-service 时的协议适配。"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from agent_orchestrator.models.mcp import MCPServer
from agent_orchestrator.services import mcp_runtime
from agent_orchestrator.services.mcp_client import MCPAuthRequired


def _server() -> MCPServer:
    return MCPServer(
        id="s-1",
        account_id="a-1",
        name="remote",
        url="http://mcp.local/mcp",
        transport="http",
        timeout_seconds=5,
        enabled=True,
        auto_approve=False,
        args=[],
        tools_allowlist=[],
        tools_cache=[],
    )


def _transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("X-Internal-Secret") != "secret":
            return httpx.Response(401, json={"code": "internal.forbidden"})
        if request.url.path.endswith("/list-tools"):
            return httpx.Response(
                200,
                json={
                    "tools": [
                        {
                            "name": "echo",
                            "description": "Echo",
                            "input_schema": {"type": "object"},
                            "annotations": {"readOnlyHint": True},
                        }
                    ]
                },
            )
        if request.url.path.endswith("/call"):
            body = json.loads(request.content)
            assert body["tool"] == "echo"
            return httpx.Response(
                200,
                json={
                    "is_error": False,
                    "text": "pong",
                    "structured_content": {"text": "pong"},
                    "content_blocks": [],
                },
            )
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_connector_runtime_list_and_call() -> None:
    mcp_runtime.configure_connector_runtime(
        base_url="http://connector.local",
        internal_secret="secret",
        backend="connector",
        transport=_transport(),
    )
    try:

        async def scenario() -> None:
            tools = await mcp_runtime.refresh_tools(
                _server(), "mcp-secret", token="token-1"
            )
            assert tools[0].name == "echo"
            assert tools[0].annotations["readOnlyHint"] is True
            text = await mcp_runtime._call_tool_once(
                _server(), "mcp-secret", "token-1", "echo", {"text": "hi"}
            )
            assert text == "pong"

        asyncio.run(scenario())
    finally:
        mcp_runtime.configure_connector_runtime(
            base_url=None, internal_secret="", backend="local"
        )


def test_connector_runtime_401_becomes_auth_required() -> None:
    mcp_runtime.configure_connector_runtime(
        base_url="http://connector.local",
        internal_secret="secret",
        backend="connector",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                400, json={"code": "connector.mcp_auth_required", "message": "需要授权"}
            )
        ),
    )
    try:
        with pytest.raises(MCPAuthRequired):
            asyncio.run(
                mcp_runtime._call_tool_once(
                    _server(), "mcp-secret", "token-1", "echo", {}
                )
            )
    finally:
        mcp_runtime.configure_connector_runtime(
            base_url=None, internal_secret="", backend="local"
        )
