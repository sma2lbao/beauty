"""MCP 预设连接的幂等创建。"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from connector_service.core.config import Settings
from connector_service.mcp.presets import MCPPreset, preset_for_key, preset_for_url
from connector_service.models.mcp import MCPConnection
from connector_service.repositories import MCPConnectionRepository
from connector_service.schemas.mcp import MCPConnectionCreate, MCPConnectionRead
from connector_service.services.mcp_connections import _read, create_connection


def _preset_connection_name(preset: MCPPreset, taken: set[str]) -> str:
    """预设名被占用时的回退名:保持 MCPConnectionCreate 的 name 字符集。"""
    base = preset.name
    if base not in taken:
        return base
    index = 2
    while f"{base}-{index}" in taken:
        index += 1
    return f"{base}-{index}"


async def ensure_preset(
    session: AsyncSession,
    account_id: str,
    key: str,
    *,
    settings: Settings,
) -> MCPConnectionRead:
    """按预设幂等建连接:同 url 已存在就直接返回(反复点「连接」不重复建)。

    新建时固定 transport=http、auto_approve=False(未信任,写工具仍逐次确认)、
    tools_allowlist 为空(预设的工具集合由 server 侧 tools/list 决定)。
    """
    preset = preset_for_key(key)
    connections = await MCPConnectionRepository(session).list_scoped(
        account_id, order_by=[MCPConnection.created_at]
    )
    for connection in connections:
        matched = preset_for_url(connection.url)
        if matched is not None and matched.key == preset.key:
            return await _read(session, connection)
    data = MCPConnectionCreate(
        name=_preset_connection_name(preset, {c.name for c in connections}),
        transport="http",
        url=preset.url,
        auto_approve=False,
        tools_allowlist=[],
    )
    return await create_connection(session, account_id, data, settings=settings)
