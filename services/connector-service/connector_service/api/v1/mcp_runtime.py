"""出站 MCP runtime 内部端点。

控制面(orchestrator / 后续 tool-service)通过内部密钥调用;本服务不读取账号库,
只按请求里的目标描述执行协议操作。
"""

from __future__ import annotations

from common.service_kit import auth_dependencies
from fastapi import APIRouter, Request

from connector_service.core.config import Settings
from connector_service.mcp import client as mcp_client
from connector_service.mcp.client import MCPAuthRequired, MCPClientError, MCPTarget
from connector_service.schemas.mcp import (
    MCPRuntimeCallRead,
    MCPRuntimeCallRequest,
    MCPRuntimeListToolsRead,
    MCPRuntimeListToolsRequest,
)

router = APIRouter(prefix="/internal/mcp/runtime", tags=["mcp-runtime"])

InternalAuth = auth_dependencies(
    error_code="connector.internal_forbidden",
    error_message="内部调用未开放",
)


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _target(payload: MCPRuntimeListToolsRequest | MCPRuntimeCallRequest) -> MCPTarget:
    return MCPTarget(
        url=payload.target.url,
        token=payload.target.token,
        protocol_version=payload.target.protocol_version,
        timeout_seconds=payload.target.timeout_seconds,
    )


def _transport(request: Request):
    return getattr(request.app.state, "mcp_http_transport", None)


@router.post("/list-tools", response_model=MCPRuntimeListToolsRead)
async def runtime_list_tools(
    payload: MCPRuntimeListToolsRequest,
    request: Request,
    _internal: InternalAuth,
) -> MCPRuntimeListToolsRead:
    try:
        tools = await mcp_client.list_tools(
            _target(payload),
            http_transport=_transport(request),
            allowed_hosts=_settings(request).mcp_allowed_host_list,
        )
    except MCPAuthRequired:
        raise
    except MCPClientError:
        raise
    return MCPRuntimeListToolsRead(tools=tools)


@router.post("/call", response_model=MCPRuntimeCallRead)
async def runtime_call(
    payload: MCPRuntimeCallRequest,
    request: Request,
    _internal: InternalAuth,
) -> MCPRuntimeCallRead:
    result = await mcp_client.call_tool(
        _target(payload),
        tool_name=payload.tool,
        arguments=payload.arguments,
        http_transport=_transport(request),
        allowed_hosts=_settings(request).mcp_allowed_host_list,
    )
    return MCPRuntimeCallRead(**result)
