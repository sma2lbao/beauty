"""博客 MCP JSON-RPC 方法分派(双协议栈)。"""

from __future__ import annotations

from typing import Any

from common.errors import NotFoundError

from api_gateway.core.config import Settings
from api_gateway.services.blog_mcp_catalog import tool_catalog

from .client import BlogClient
from .protocol import (
    CALL_SCOPE,
    PROTOCOL_VERSION_LEGACY,
    PROTOCOL_VERSION_STATELESS,
    READ_SCOPE,
    RESOURCE_SCOPE,
    SERVER_CAPABILITIES,
    SERVER_INFO,
    SERVER_INSTRUCTIONS,
    MCPMethodNotFoundError,
    MCPPrincipal,
    _require_scope,
    discover_result,
)
from .resources import list_resources, read_resource
from .tools import _tool_result, call_tool


async def handle_jsonrpc(
    blog: BlogClient,
    settings: Settings,
    principal: MCPPrincipal,
    payload: dict[str, Any],
    *,
    protocol_version: str = PROTOCOL_VERSION_LEGACY,
) -> dict[str, Any]:
    """按协议栈分派 JSON-RPC 方法(与 orchestrator 公开 MCP 语义一致)。"""
    stateless = protocol_version == PROTOCOL_VERSION_STATELESS
    method = payload.get("method")
    params = payload.get("params") or {}
    if stateless and method == "server/discover":
        return discover_result()
    if method == "initialize":
        return {
            "protocolVersion": (
                PROTOCOL_VERSION_STATELESS if stateless else PROTOCOL_VERSION_LEGACY
            ),
            "capabilities": dict(SERVER_CAPABILITIES),
            "serverInfo": dict(SERVER_INFO),
            "instructions": SERVER_INSTRUCTIONS,
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        _require_scope(principal, READ_SCOPE)
        return {"tools": tool_catalog()}
    if method == "tools/call":
        _require_scope(principal, CALL_SCOPE)
        name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return _tool_result("arguments 必须是对象", is_error=True)
        return await call_tool(blog, principal, name, arguments)
    if method == "resources/list":
        _require_scope(principal, RESOURCE_SCOPE)
        return {"resources": await list_resources(blog)}
    if method == "resources/read":
        _require_scope(principal, RESOURCE_SCOPE)
        return {"contents": await read_resource(blog, str(params.get("uri") or ""))}
    if stateless or method == "server/discover":
        raise MCPMethodNotFoundError(str(method))
    raise NotFoundError("mcp.method_not_found", f"未知 MCP 方法:{method}")
