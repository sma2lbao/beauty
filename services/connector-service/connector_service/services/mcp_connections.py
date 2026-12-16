"""出站 MCP 连接管理、工具目录刷新与执行。"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any

import httpx
from common.errors import AppError, ConflictError
from common.logging import get_logger
from sqlalchemy.ext.asyncio import AsyncSession

from connector_service.core.config import Settings
from connector_service.mcp import client as mcp_client
from connector_service.mcp import oauth as mcp_oauth
from connector_service.mcp.client import MCPAuthRequired, MCPClientError, MCPTarget
from connector_service.mcp.crypto import decrypt_token, encrypt_token
from connector_service.models.mcp import MCPConnection, MCPConnectionAuth
from connector_service.repositories import (
    MCPConnectionAuthRepository,
    MCPConnectionRepository,
)
from connector_service.schemas.mcp import (
    MCPConnectionCreate,
    MCPConnectionRead,
    MCPConnectionUpdate,
    MCPOAuthStartRead,
    MCPTestRead,
    MCPToolRead,
)

logger = get_logger(__name__)


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", value.lower()).strip("_") or "server"


def _now() -> datetime:
    return datetime.now(UTC)


def _oauth_fields(
    auth: MCPConnectionAuth | None, connection: MCPConnection
) -> dict[str, Any]:
    if auth is None:
        return {
            "has_oauth": connection.last_status == "auth_required",
            "oauth_authorized": False,
        }
    return {
        "has_oauth": bool(auth.client_id) or connection.last_status == "auth_required",
        "oauth_authorized": bool(
            auth.encrypted_access_token or auth.encrypted_refresh_token
        ),
        "oauth_scopes": list(auth.scopes or []),
        "oauth_expires_at": auth.expires_at,
        "oauth_authorization_server": auth.authorization_server,
        "oauth_error": auth.last_error,
    }


def _to_read(
    connection: MCPConnection, auth: MCPConnectionAuth | None = None
) -> MCPConnectionRead:
    return MCPConnectionRead(
        id=connection.id,
        name=connection.name,
        transport="http",
        url=connection.url,
        enabled=connection.enabled,
        auto_approve=connection.auto_approve,
        has_token=bool(connection.encrypted_token),
        token_hint=connection.token_hint,
        tools_allowlist=list(connection.tools_allowlist or []),
        tools=[
            MCPToolRead(**tool)
            for tool in (connection.tools_cache or [])
            if isinstance(tool, dict)
        ],
        timeout_seconds=connection.timeout_seconds,
        protocol_version=connection.protocol_version,
        last_status=connection.last_status,
        last_checked_at=connection.last_checked_at,
        last_error=connection.last_error,
        created_at=connection.created_at,
        **_oauth_fields(auth, connection),
    )


async def _read(
    session: AsyncSession,
    connection: MCPConnection,
) -> MCPConnectionRead:
    auth = await MCPConnectionAuthRepository(session).get_for_connection(
        connection.account_id, connection.id
    )
    return _to_read(connection, auth)


async def list_connections(
    session: AsyncSession, account_id: str
) -> list[MCPConnectionRead]:
    connections = await MCPConnectionRepository(session).list_scoped(
        account_id, order_by=[MCPConnection.created_at]
    )
    auths = {
        row.connection_id: row
        for row in await MCPConnectionAuthRepository(session).list_scoped(account_id)
    }
    return [
        _to_read(connection, auths.get(connection.id)) for connection in connections
    ]


async def get_connection(
    session: AsyncSession, account_id: str, connection_id: str
) -> MCPConnectionRead:
    connection = await MCPConnectionRepository(session).require_for_account(
        account_id, connection_id
    )
    return await _read(session, connection)


async def create_connection(
    session: AsyncSession,
    account_id: str,
    data: MCPConnectionCreate,
    *,
    settings: Settings,
) -> MCPConnectionRead:
    repo = MCPConnectionRepository(session)
    if await repo.find_by_name(account_id, data.name) is not None:
        raise ConflictError("connector.mcp_connection_exists", "同名 MCP 连接已存在")
    data.check()
    token = (data.token or "").strip()
    connection = MCPConnection(
        account_id=account_id,
        name=data.name,
        url=data.url.strip(),
        protocol_version=mcp_client.normalize_protocol_version(data.protocol_version),
        timeout_seconds=data.timeout_seconds,
        enabled=data.enabled,
        auto_approve=data.auto_approve,
        tools_allowlist=list(data.tools_allowlist),
        tools_cache=[],
        encrypted_token=(encrypt_token(settings.mcp_secret, token) if token else None),
        token_hint=token[-4:] if token else None,
    )
    await repo.add(connection)
    return _to_read(connection)


async def update_connection(
    session: AsyncSession,
    account_id: str,
    connection_id: str,
    data: MCPConnectionUpdate,
    *,
    settings: Settings,
) -> MCPConnectionRead:
    repo = MCPConnectionRepository(session)
    connection = await repo.require_for_account(account_id, connection_id)
    if data.name is not None and data.name != connection.name:
        if await repo.find_by_name(account_id, data.name) is not None:
            raise ConflictError(
                "connector.mcp_connection_exists", "同名 MCP 连接已存在"
            )
        connection.name = data.name
    if data.url is not None:
        payload = MCPConnectionCreate(
            name=connection.name,
            url=data.url,
            protocol_version=connection.protocol_version,
            timeout_seconds=connection.timeout_seconds,
        )
        payload.check()
        connection.url = data.url.strip()
        connection.tools_cache = []
    if data.token is not None:
        token = data.token.strip()
        connection.encrypted_token = (
            encrypt_token(settings.mcp_secret, token) if token else None
        )
        connection.token_hint = token[-4:] if token else None
    if data.enabled is not None:
        connection.enabled = data.enabled
    if data.auto_approve is not None:
        connection.auto_approve = data.auto_approve
    if data.tools_allowlist is not None:
        connection.tools_allowlist = list(data.tools_allowlist)
    if data.timeout_seconds is not None:
        connection.timeout_seconds = data.timeout_seconds
    if data.protocol_version is not None:
        connection.protocol_version = mcp_client.normalize_protocol_version(
            data.protocol_version
        )
        connection.tools_cache = []
    await session.flush()
    return await _read(session, connection)


async def delete_connection(
    session: AsyncSession,
    account_id: str,
    connection_id: str,
) -> None:
    repo = MCPConnectionRepository(session)
    connection = await repo.require_for_account(account_id, connection_id)
    auth_repo = MCPConnectionAuthRepository(session)
    auth = await auth_repo.get_for_connection(account_id, connection_id)
    if auth is not None:
        await auth_repo.delete(auth)
    await repo.delete(connection)


def _target(connection: MCPConnection, token: str | None) -> MCPTarget:
    return MCPTarget(
        url=connection.url,
        token=token,
        protocol_version=connection.protocol_version,
        timeout_seconds=float(connection.timeout_seconds),
    )


async def resolve_token(
    session: AsyncSession,
    connection: MCPConnection,
    settings: Settings,
    *,
    force: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
) -> str | None:
    if connection.encrypted_token:
        return decrypt_token(settings.mcp_secret, connection.encrypted_token)
    return await mcp_oauth.access_token(
        session,
        connection.account_id,
        connection.id,
        settings=settings,
        secret=settings.mcp_secret,
        force_refresh=force,
        transport=transport,
    )


def _cache_tools(connection: MCPConnection, tools: list[dict[str, Any]]) -> None:
    connection.tools_cache = tools


async def refresh_tools(
    session: AsyncSession,
    connection: MCPConnection,
    settings: Settings,
    *,
    token: str | None = None,
    transport: Any = None,
) -> list[dict[str, Any]]:
    if token is None:
        token = await resolve_token(session, connection, settings)
    tools = await mcp_client.list_tools(
        _target(connection, token),
        http_transport=transport,
        allowed_hosts=settings.mcp_allowed_host_list,
    )
    _cache_tools(connection, tools)
    connection.last_status = "ok"
    connection.last_error = None
    connection.last_checked_at = _now()
    return tools


async def test_connection(
    session: AsyncSession,
    account_id: str,
    connection_id: str,
    *,
    settings: Settings,
    transport: Any = None,
) -> MCPTestRead:
    connection = await MCPConnectionRepository(session).require_for_account(
        account_id, connection_id
    )
    try:
        tools = await refresh_tools(session, connection, settings, transport=transport)
    except MCPAuthRequired as exc:
        connection.last_status = "auth_required"
        connection.last_error = str(exc)
        connection.last_checked_at = _now()
        return MCPTestRead(
            ok=False,
            detail=str(exc),
            tools=[],
            auth_required=True,
        )
    except AppError as exc:
        connection.last_status = "error"
        connection.last_error = exc.message[:500]
        connection.last_checked_at = _now()
        return MCPTestRead(ok=False, detail=exc.message, tools=[])
    except Exception as exc:  # noqa: BLE001 - 测试端点返回可读失败
        detail = f"{type(exc).__name__}: {exc}"[:500]
        connection.last_status = "error"
        connection.last_error = detail
        connection.last_checked_at = _now()
        return MCPTestRead(ok=False, detail=detail, tools=[])
    return MCPTestRead(
        ok=True,
        detail=f"连接成功，发现 {len(tools)} 个工具",
        tools=[MCPToolRead(**tool) for tool in tools],
    )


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
    token = await resolve_token(session, connection, settings, transport=transport)
    try:
        result = await mcp_client.call_tool(
            _target(connection, token),
            tool_name=tool_name,
            arguments=arguments,
            http_transport=transport,
            allowed_hosts=settings.mcp_allowed_host_list,
        )
        connection.last_status = "ok"
        connection.last_error = None
        connection.last_checked_at = _now()
        return {
            "ok": True,
            "data": result,
            "text": _content_text(result),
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
        }


def tool_descriptors(connections: list[MCPConnection]) -> list[dict[str, Any]]:
    """把账号内启用的 MCP 工具映射成 Host 可消费的目录项。"""
    descriptors: list[dict[str, Any]] = []
    for connection in connections:
        if not connection.enabled:
            continue
        namespace = _slug(connection.name)
        allowlist = list(connection.tools_allowlist or [])
        for tool in connection.tools_cache or []:
            if not isinstance(tool, dict):
                continue
            name = str(tool.get("name") or "")
            if not name or (allowlist and name not in allowlist):
                continue
            descriptors.append(
                {
                    "name": f"mcp__{namespace}__{name}",
                    "server_id": connection.id,
                    "server_name": connection.name,
                    "tool_name": name,
                    "title": str(tool.get("title") or name),
                    "description": str(tool.get("description") or ""),
                    "input_schema": tool.get("input_schema") or {},
                    "output_schema": tool.get("output_schema"),
                    "annotations": tool.get("annotations") or {},
                }
            )
    return descriptors


async def start_oauth(
    session: AsyncSession,
    account_id: str,
    connection_id: str,
    *,
    settings: Settings,
    next_path: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> MCPOAuthStartRead:
    authorize_url = await mcp_oauth.start_authorization(
        session,
        account_id,
        connection_id,
        settings=settings,
        secret=settings.mcp_secret,
        next_path=next_path,
        transport=transport,
    )
    return MCPOAuthStartRead(
        authorize_url=authorize_url,
        expires_in=settings.mcp_oauth_state_ttl_seconds,
    )
