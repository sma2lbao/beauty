"""stdio MCP Client 端点。

HTTP MCP 的连接管理、OAuth 与预设已迁到 connector-service,由 Web 通过
`/api/connector/v1/mcp/*` 直接访问;本服务只保留由 workspace-service 沙箱
执行本地进程的 stdio MCP 管理。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_orchestrator.api.deps import (
    get_account_id,
    get_mcp_stdio_pool,
    get_session,
    get_settings,
)
from agent_orchestrator.core.config import Settings
from agent_orchestrator.schemas.mcp import (
    MCPServerCreate,
    MCPServerRead,
    MCPServerUpdate,
    MCPTestRead,
)
from agent_orchestrator.services import mcp_servers
from agent_orchestrator.services.mcp_stdio import StdioSandboxPool

router = APIRouter(prefix="/mcp/servers", tags=["mcp"])

DBSession = Annotated[AsyncSession, Depends(get_session)]
AccountId = Annotated[str, Depends(get_account_id)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
PoolDep = Annotated[StdioSandboxPool | None, Depends(get_mcp_stdio_pool)]


@router.get("", response_model=list[MCPServerRead])
async def list_servers(
    session: DBSession, account_id: AccountId, settings: SettingsDep
) -> list[MCPServerRead]:
    return await mcp_servers.list_servers(
        session, account_id, secret=settings.mcp_secret
    )


@router.post("", response_model=MCPServerRead, status_code=status.HTTP_201_CREATED)
async def create_server(
    body: MCPServerCreate,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
) -> MCPServerRead:
    return await mcp_servers.create_server(
        session,
        account_id,
        body,
        secret=settings.mcp_secret,
        allowlist=settings.mcp_stdio_command_allowlist,
    )


@router.patch("/{server_id}", response_model=MCPServerRead)
async def update_server(
    server_id: str,
    body: MCPServerUpdate,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
) -> MCPServerRead:
    return await mcp_servers.update_server(
        session,
        account_id,
        server_id,
        body,
        secret=settings.mcp_secret,
        allowlist=settings.mcp_stdio_command_allowlist,
    )


@router.delete("/{server_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_server(
    server_id: str, session: DBSession, account_id: AccountId
) -> None:
    await mcp_servers.delete_server(session, account_id, server_id)


@router.post("/{server_id}/test", response_model=MCPTestRead)
async def test_server(
    server_id: str,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
    pool: PoolDep,
) -> MCPTestRead:
    return await mcp_servers.test_server(
        session,
        account_id,
        server_id,
        secret=settings.mcp_secret,
        pool=pool,
    )
