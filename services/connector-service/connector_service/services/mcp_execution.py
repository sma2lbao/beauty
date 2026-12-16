"""MCP 连接工具执行:token 刷新重试与结果信封。"""

from __future__ import annotations

import json
from typing import Any

from common.errors import AppError, ConflictError
from common.logging import get_logger
from sqlalchemy.ext.asyncio import AsyncSession

from connector_service.core.config import Settings
from connector_service.mcp import client as mcp_client
from connector_service.mcp.client import MCPAuthRequired, MCPClientError
from connector_service.models.mcp import MCPConnection
from connector_service.repositories import MCPConnectionRepository
from connector_service.services.mcp_connections import _now, _target, resolve_token

logger = get_logger(__name__)


def _content_text(result: dict[str, Any]) -> str:
    if result.get("is_error"):
        return json.dumps(
            {"error": "MCP 工具返回错误", "content": result.get("content_blocks")},
            ensure_ascii=False,
        )
    return str(result.get("text") or "")


async def execute_tool(
    session: AsyncSession,
    account_id: str,
    connection_id: str,
    tool_name: str,
    arguments: dict[str, Any],
    *,
    settings: Settings,
    transport: Any = None,
) -> dict[str, Any]:
    connection = await MCPConnectionRepository(session).require_for_account(
        account_id, connection_id
    )
    if not connection.enabled:
        raise ConflictError("connector.mcp_connection_disabled", "MCP 连接已停用")
    allowlist = list(connection.tools_allowlist or [])
    if allowlist and tool_name not in allowlist:
        raise AppError(
            "connector.mcp_tool_denied",
            f"MCP 工具不在允许列表内:{tool_name}",
        )
    connection_id = connection.id
    try:
        result = await _call_tool_with_refresh(
            session,
            connection,
            settings,
            tool_name=tool_name,
            arguments=arguments,
            transport=transport,
        )
        connection.last_status = "ok"
        connection.last_error = None
        connection.last_checked_at = _now()
        return {
            "ok": True,
            "data": result,
            "text": _content_text(result),
            "connection_id": connection_id,
        }
    except MCPAuthRequired as exc:
        connection.last_status = "auth_required"
        connection.last_error = str(exc)
        connection.last_checked_at = _now()
        return {
            "ok": False,
            "error": {
                "code": exc.code,
                "message": exc.message,
                "retryable": False,
            },
            "connection_id": connection_id,
        }
    except (MCPClientError, AppError) as exc:
        connection.last_status = "error"
        connection.last_error = exc.message[:500]
        connection.last_checked_at = _now()
        return {
            "ok": False,
            "error": {
                "code": exc.code,
                "message": exc.message,
                "retryable": True,
            },
            "connection_id": connection_id,
        }


async def _call_tool_with_refresh(
    session: AsyncSession,
    connection: MCPConnection,
    settings: Settings,
    *,
    tool_name: str,
    arguments: dict[str, Any],
    transport: Any = None,
) -> dict[str, Any]:
    """调用工具;401 时强制刷新一次 OAuth token 并重试(仅重试一次)。

    静态 token 连接没有可刷新的凭证,直接按 auth_required 返回;refresh token
    缺失/刷新失败也保留原始 401 语义,避免把授权问题伪装成上游 5xx。
    """
    token = await resolve_token(session, connection, settings, transport=transport)
    try:
        return await mcp_client.call_tool(
            _target(connection, token),
            tool_name=tool_name,
            arguments=arguments,
            http_transport=transport,
            allowed_hosts=settings.mcp_allowed_host_list,
        )
    except MCPAuthRequired as first:
        if connection.encrypted_token:
            raise
        try:
            refreshed = await resolve_token(
                session,
                connection,
                settings,
                force=True,
                transport=transport,
            )
        except Exception as exc:  # noqa: BLE001 - 刷新失败按原始 401 返回
            logger.warning(
                "mcp oauth refresh after 401 failed",
                connection_id=connection.id,
                error=f"{type(exc).__name__}: {exc}",
            )
            raise first from exc
        if not refreshed or refreshed == token:
            raise
        return await mcp_client.call_tool(
            _target(connection, refreshed),
            tool_name=tool_name,
            arguments=arguments,
            http_transport=transport,
            allowed_hosts=settings.mcp_allowed_host_list,
        )
