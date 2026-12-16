"""出站 MCP runtime:官方 SDK 协议、结果规范化、出站地址校验。"""

from __future__ import annotations

import json
from typing import Any

import httpx2
import pytest
from common.errors import AppError
from connector_service.mcp.client import (
    MCPAuthRequired,
    MCPTarget,
    call_tool,
    list_tools,
    normalize_protocol_version,
)
from connector_service.mcp.guard import MCPBlockedTargetError, assert_url_allowed


def modern_handler(
    request: httpx2.Request,
    *,
    auth_status: int | None = None,
    calls: list[dict[str, Any]] | None = None,
) -> httpx2.Response:
    if auth_status is not None:
        return httpx2.Response(
            auth_status,
            headers={"WWW-Authenticate": 'Bearer resource_metadata="http://x"'},
            json={"error": "unauthorized"},
        )
    if request.method == "GET":
        return httpx2.Response(405)
    body = json.loads(request.content or b"{}")
    if calls is not None:
        calls.append(body)
    method = body.get("method")
    request_id = body.get("id")
    common = {"ttlMs": 0, "cacheScope": "public", "resultType": "complete"}
    if method == "server/discover":
        result = {
            **common,
            "supportedVersions": ["2026-07-28"],
            "serverInfo": {"name": "fake", "version": "1"},
            "capabilities": {"tools": {}},
        }
    elif method == "tools/list":
        result = {
            **common,
            "tools": [
                {
                    "name": "echo",
                    "description": "Echo text",
                    "inputSchema": {"type": "object"},
                    "annotations": {"readOnlyHint": True},
                }
            ],
        }
    elif method == "tools/call":
        result = {
            "content": [{"type": "text", "text": "hi"}],
            "isError": False,
            "structuredContent": {"value": "hi"},
            "resultType": "complete",
        }
    else:
        return httpx2.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32601, "message": "not found"},
            },
        )
    return httpx2.Response(
        200, json={"jsonrpc": "2.0", "id": request_id, "result": result}
    )


def test_normalize_protocol_version() -> None:
    assert normalize_protocol_version("auto") == "auto"
    assert normalize_protocol_version("2025-03-26") == "2025-03-26"
    assert normalize_protocol_version("2026-07-28") == "2026-07-28"
    with pytest.raises(AppError) as exc:
        normalize_protocol_version("bad")
    assert exc.value.code == "connector.mcp_protocol_invalid"


async def test_list_and_call_tools_through_sdk() -> None:
    calls: list[dict[str, Any]] = []
    transport = httpx2.MockTransport(lambda req: modern_handler(req, calls=calls))
    target = MCPTarget(url="https://mcp.example/mcp", token="secret")
    tools = await list_tools(
        target, http_transport=transport, allowed_hosts=("mcp.example",)
    )
    assert tools[0]["name"] == "echo"
    assert tools[0]["annotations"]["readOnlyHint"] is True
    assert calls[0]["method"] == "server/discover"

    result = await call_tool(
        target,
        tool_name="echo",
        arguments={"text": "hi"},
        http_transport=transport,
        allowed_hosts=("mcp.example",),
    )
    assert result["is_error"] is False
    assert result["text"] == "hi"
    assert result["structured_content"] == {"value": "hi"}


async def test_401_becomes_auth_required() -> None:
    transport = httpx2.MockTransport(lambda req: modern_handler(req, auth_status=401))
    with pytest.raises(MCPAuthRequired):
        await list_tools(
            MCPTarget(url="https://mcp.example/mcp"),
            http_transport=transport,
            allowed_hosts=("mcp.example",),
        )


async def test_guard_blocks_private_and_localhost_targets() -> None:
    with pytest.raises(MCPBlockedTargetError):
        await assert_url_allowed("http://127.0.0.1:8001/mcp")
    with pytest.raises(MCPBlockedTargetError):
        await assert_url_allowed("http://localhost/mcp")
    with pytest.raises(AppError) as exc:
        await assert_url_allowed("file:///etc/passwd")
    assert exc.value.code == "connector.mcp_url_invalid"
    # 显式白名单按主机名放行
    await assert_url_allowed("http://127.0.0.1:8001/mcp", allowed_hosts=("127.0.0.1",))
