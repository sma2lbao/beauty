"""出站 MCP 连接管理端点。

用户侧经 API 网关调用;内部端点供 Host/tool-service 拉取工具目录与执行调用。
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from common.errors import AppError
from common.service_kit import auth_dependencies
from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from connector_service.api.deps import (
    get_account_id,
    get_internal_account_id,
    get_session,
)
from connector_service.core.config import Settings
from connector_service.core.http import get_http_transport
from connector_service.mcp import oauth as mcp_oauth
from connector_service.mcp import presets as mcp_presets
from connector_service.models.mcp import MCPConnection
from connector_service.repositories import MCPConnectionRepository
from connector_service.schemas.mcp import (
    MCPConnectionCreate,
    MCPConnectionRead,
    MCPConnectionUpdate,
    MCPOAuthStartRead,
    MCPOAuthStartRequest,
    MCPPresetListRead,
    MCPPresetRead,
    MCPTestRead,
)
from connector_service.services import mcp_connections as connections_service
from connector_service.services import mcp_execution
from connector_service.services import mcp_presets as mcp_presets_service

router = APIRouter(prefix="/mcp", tags=["mcp"])
internal_router = APIRouter(prefix="/internal/mcp", tags=["mcp-internal"])

DBSession = Depends(get_session)
AccountId = Depends(get_account_id)
InternalAuth = auth_dependencies(
    error_code="connector.internal_forbidden",
    error_message="内部调用未开放",
)
InternalAccount = Depends(get_internal_account_id)


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _transport(request: Request):
    return getattr(request.app.state, "mcp_http_transport", None)


def _app_origin(settings: Settings) -> str:
    parsed = urlsplit(settings.oauth_success_redirect)
    return f"{parsed.scheme}://{parsed.netloc}"


@router.get("/servers", response_model=list[MCPConnectionRead])
async def list_servers(
    session: AsyncSession = DBSession,
    account_id: str = AccountId,
) -> list[MCPConnectionRead]:
    return await connections_service.list_connections(session, account_id)


@router.get("/presets", response_model=MCPPresetListRead)
async def list_presets() -> MCPPresetListRead:
    """内置 MCP 预设清单(前端据此渲染预设连接器卡片)。"""
    return MCPPresetListRead(
        presets=[
            MCPPresetRead(
                key=preset.key,
                name=preset.name,
                url=preset.url,
                description=preset.description,
                docs_url=preset.docs_url,
            )
            for preset in mcp_presets.list_presets()
        ]
    )


@router.post("/presets/{key}", response_model=MCPConnectionRead)
async def ensure_preset(
    key: str,
    request: Request,
    session: AsyncSession = DBSession,
    account_id: str = AccountId,
) -> MCPConnectionRead:
    """一键连接:按预设幂等创建 HTTP MCP 连接。"""
    return await mcp_presets_service.ensure_preset(
        session, account_id, key, settings=_settings(request)
    )


@router.post(
    "/servers",
    response_model=MCPConnectionRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_server(
    payload: MCPConnectionCreate,
    request: Request,
    session: AsyncSession = DBSession,
    account_id: str = AccountId,
) -> MCPConnectionRead:
    return await connections_service.create_connection(
        session, account_id, payload, settings=_settings(request)
    )


@router.get("/servers/{connection_id}", response_model=MCPConnectionRead)
async def get_server(
    connection_id: str,
    session: AsyncSession = DBSession,
    account_id: str = AccountId,
) -> MCPConnectionRead:
    return await connections_service.get_connection(session, account_id, connection_id)


@router.patch("/servers/{connection_id}", response_model=MCPConnectionRead)
async def update_server(
    connection_id: str,
    payload: MCPConnectionUpdate,
    request: Request,
    session: AsyncSession = DBSession,
    account_id: str = AccountId,
) -> MCPConnectionRead:
    return await connections_service.update_connection(
        session,
        account_id,
        connection_id,
        payload,
        settings=_settings(request),
    )


@router.delete("/servers/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_server(
    connection_id: str,
    session: AsyncSession = DBSession,
    account_id: str = AccountId,
) -> None:
    await connections_service.delete_connection(session, account_id, connection_id)


@router.post("/servers/{connection_id}/test", response_model=MCPTestRead)
async def test_server(
    connection_id: str,
    request: Request,
    session: AsyncSession = DBSession,
    account_id: str = AccountId,
) -> MCPTestRead:
    return await connections_service.test_connection(
        session,
        account_id,
        connection_id,
        settings=_settings(request),
        transport=_transport(request),
    )


@router.post(
    "/servers/{connection_id}/oauth/start",
    response_model=MCPOAuthStartRead,
)
async def start_oauth(
    connection_id: str,
    request: Request,
    payload: MCPOAuthStartRequest | None = None,
    session: AsyncSession = DBSession,
    account_id: str = AccountId,
) -> MCPOAuthStartRead:
    return await connections_service.start_oauth(
        session,
        account_id,
        connection_id,
        settings=_settings(request),
        next_path=payload.next if payload is not None else None,
        transport=get_http_transport(request),
    )


@router.post(
    "/servers/{connection_id}/oauth/disconnect",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def disconnect_oauth(
    connection_id: str,
    session: AsyncSession = DBSession,
    account_id: str = AccountId,
) -> None:
    await mcp_oauth.disconnect(session, account_id, connection_id)


@router.get("/oauth/callback", response_model=None)
async def oauth_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    session: AsyncSession = DBSession,
) -> RedirectResponse:
    settings = _settings(request)
    if error or not code or not state:
        payload = mcp_oauth.next_path_from_state(settings, state or "")
        target = mcp_oauth.redirect_path(
            ok=False,
            error=error or "授权回调缺少 code 或 state",
            next_path=payload,
        )
        return RedirectResponse(
            _app_origin(settings) + target,
            status_code=302,
        )
    try:
        result = await mcp_oauth.complete_authorization(
            session,
            state=state,
            code=code,
            settings=settings,
            secret=settings.mcp_secret,
            transport=get_http_transport(request),
            mcp_transport=_transport(request),
        )
    except AppError as exc:
        target = mcp_oauth.redirect_path(
            ok=False,
            error=exc.message,
            next_path=mcp_oauth.next_path_from_state(settings, state),
        )
        return RedirectResponse(
            _app_origin(settings) + target,
            status_code=302,
        )
    return RedirectResponse(
        _app_origin(settings) + result.redirect_path,
        status_code=302,
    )


@internal_router.get("/tools")
async def internal_tools(
    request: Request,
    _internal: InternalAuth,
    session: AsyncSession = DBSession,
    account_id: str = InternalAccount,
) -> dict[str, Any]:
    connections = await MCPConnectionRepository(session).list_scoped(
        account_id,
        MCPConnection.enabled.is_(True),
        order_by=[MCPConnection.created_at],
    )
    return {"tools": connections_service.tool_descriptors(connections)}


@internal_router.get("/connections")
async def internal_connections(
    _internal: InternalAuth,
    session: AsyncSession = DBSession,
    account_id: str = InternalAccount,
) -> dict[str, Any]:
    """Host 装配工具面所需的连接元数据(不含任何明文凭证)。"""
    connections = await connections_service.list_connections(session, account_id)
    return {"connections": connections}


@internal_router.post("/connections/{connection_id}/execute")
async def internal_execute(
    connection_id: str,
    request: Request,
    payload: dict[str, Any],
    _internal: InternalAuth,
    session: AsyncSession = DBSession,
    account_id: str = InternalAccount,
) -> dict[str, Any]:
    tool_name = str(payload.get("tool") or "")
    if not tool_name:
        raise AppError("connector.mcp_tool_missing", "缺少 tool 参数")
    return await mcp_execution.execute_tool(
        session,
        account_id,
        connection_id,
        tool_name,
        dict(payload.get("arguments") or {}),
        settings=_settings(request),
        transport=_transport(request),
    )
