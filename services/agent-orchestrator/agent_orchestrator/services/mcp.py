"""MCP Client 工具装配入口。

- HTTP:连接目录与执行都在 connector-service(`mcp_connector`),这里只负责
  按 Host 的显式引用、白名单与风险分级装配工具;
- stdio:仍由本进程的 workspace-service 沙箱池执行(`_make_stdio_handler`)。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from common.errors import ConflictError, NotFoundError
from common.logging import get_logger
from sqlalchemy.ext.asyncio import AsyncSession

from agent_orchestrator.models.mcp import MCPServer
from agent_orchestrator.repositories import MCPServerRepository
from agent_orchestrator.schemas.mcp import MCPToolRead
from agent_orchestrator.services import mcp_connector
from agent_orchestrator.services.mcp_connector import RemoteMCPConnection
from agent_orchestrator.services.mcp_presets import preset_for_url
from agent_orchestrator.services.mcp_runtime import (
    TRANSPORT_HTTP,
    TRANSPORT_STDIO,
    _allowed,
    _make_stdio_handler,
    _slug,
    _wrap_tool,
)
from agent_orchestrator.services.mcp_servers import (
    _require_command_allowed as _require_command_allowed,
)
from agent_orchestrator.services.mcp_servers import reference_note as reference_note
from agent_orchestrator.services.mcp_stdio import StdioSandboxPool
from agent_orchestrator.services.tools import ToolRisk, ToolSpec

logger = get_logger(__name__)

#: tools_cache 只由 /test 刷新(冷启动代价高)。
#: 超过这个时长没复测,装配时告警一次:远端工具集可能已变(新增/改名/改风险注解),
#: 而缓存里的描述与 annotations 会被当作事实用于风险分级。
TOOLS_CACHE_TTL = timedelta(days=7)


def _tool_risk(server: MCPServer, tool: MCPToolRead) -> ToolRisk:
    """按工具粒度定风险(MCP 的 annotations + 预设只读前缀)。

    顺序即优先级:
    1. destructiveHint=True → DANGER(服务端自己声明有破坏性,压过一切);
    2. readOnlyHint=True → READ;
    3. 命中内置预设(按 url 匹配)且工具名命中只读前缀 → READ;
    4. 账号信任该 server(auto_approve) → WRITE(自动执行);
    5. 其余 → DANGER(对话路径没有审批流,一律不执行)。
    """
    annotations = tool.annotations if isinstance(tool.annotations, dict) else {}
    if annotations.get("destructiveHint") is True:
        return ToolRisk.DANGER
    if annotations.get("readOnlyHint") is True:
        return ToolRisk.READ
    preset = preset_for_url(server.url)
    if preset is not None and any(
        tool.name.startswith(prefix) for prefix in preset.read_prefixes
    ):
        return ToolRisk.READ
    if server.auto_approve:
        return ToolRisk.WRITE
    return ToolRisk.DANGER


def _tool_risk_connection(
    connection: RemoteMCPConnection, tool: MCPToolRead
) -> ToolRisk:
    """远程连接的风险分级与本地 stdio server 同口径。"""
    annotations = tool.annotations if isinstance(tool.annotations, dict) else {}
    if annotations.get("destructiveHint") is True:
        return ToolRisk.DANGER
    if annotations.get("readOnlyHint") is True:
        return ToolRisk.READ
    preset = preset_for_url(connection.url)
    if preset is not None and any(
        tool.name.startswith(prefix) for prefix in preset.read_prefixes
    ):
        return ToolRisk.READ
    if connection.auto_approve:
        return ToolRisk.WRITE
    return ToolRisk.DANGER


def _tools_cache_stale(server: MCPServer, now: datetime) -> bool:
    """缓存是否已过期:没有工具或从未测过都不算过期(没有可陈旧的东西)。"""
    checked = server.last_checked_at
    if not server.tools_cache or checked is None:
        return False
    if checked.tzinfo is None:
        checked = checked.replace(tzinfo=UTC)
    return now - checked > TOOLS_CACHE_TTL


def _allowed_connection(connection: RemoteMCPConnection, tool_name: str) -> bool:
    allowlist = list(connection.tools_allowlist or [])
    return not allowlist or tool_name in allowlist


def _make_connector_handler(account_id: str, connection_id: str, tool_name: str):
    """经 connector-service 执行 HTTP MCP 工具;错误转换为可回喂文本。"""

    async def handler(args: dict[str, Any]) -> str:
        try:
            body = await mcp_connector.execute_connection_tool(
                account_id, connection_id, tool_name, args
            )
        except Exception as exc:  # noqa: BLE001 - 工具失败回喂错误文本
            return json.dumps(
                {"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False
            )
        if body.get("ok"):
            return str(body.get("text") or "")
        error = body.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        message = (
            str(error.get("message") or "MCP 工具调用失败")
            if isinstance(error, dict)
            else "MCP 工具调用失败"
        )
        if code == "connector.mcp_auth_required":
            return json.dumps(
                {
                    "error": "该 MCP server 需要重新授权，工具未执行",
                    "code": "mcp.auth_required",
                    "detail": message,
                    "hint": "请重新授权或更新该 server 的访问令牌后重试",
                },
                ensure_ascii=False,
            )
        return json.dumps({"error": message, "code": code}, ensure_ascii=False)

    return handler


def _connector_tool_specs(
    account_id: str,
    connections: Sequence[RemoteMCPConnection],
    server_ids: Sequence[str] | None,
) -> list[ToolSpec]:
    """把 connector-service 目录里的 HTTP MCP 连接装配成 Host ToolSpec。"""
    wanted = set(server_ids) if server_ids else None
    specs: list[ToolSpec] = []
    for connection in connections:
        if not connection.enabled:
            continue
        if wanted is not None and connection.id not in wanted:
            continue
        slug = _slug(connection.name)
        for tool in connection.tools:
            if not tool.name or not _allowed_connection(connection, tool.name):
                continue
            handler = _make_connector_handler(account_id, connection.id, tool.name)
            specs.append(
                ToolSpec(
                    name=f"mcp__{slug}__{tool.name}",
                    description=tool.description or f"MCP {connection.name} 工具",
                    parameters=tool.input_schema or {"type": "object"},
                    handler=handler,
                    risk=_tool_risk_connection(connection, tool),
                )
            )
    return specs


async def tool_specs(
    session: AsyncSession,
    account_id: str,
    *,
    secret: str,
    pool: StdioSandboxPool | None = None,
    server_ids: Sequence[str] | None = None,
) -> list[ToolSpec]:
    """把 HTTP(connector-service 目录)与本地 stdio MCP 工具并入工具面。

    server_ids 非空 = 用户显式引用了这些 server:只装配它们;None / 空序列
    维持现状(全部已启用的连接)。
    """
    specs: list[ToolSpec] = []
    remote = await mcp_connector.list_connections(account_id)
    if remote is None:
        logger.warning(
            "MCP connector 目录不可用,HTTP MCP 工具本次不装配",
            account_id=account_id,
        )
    else:
        specs.extend(_connector_tool_specs(account_id, remote, server_ids))

    servers = await MCPServerRepository(session).list_scoped(
        account_id, MCPServer.enabled.is_(True), order_by=[MCPServer.created_at]
    )
    servers = [
        server
        for server in servers
        if (server.transport or TRANSPORT_HTTP) == TRANSPORT_STDIO
    ]
    if server_ids:
        wanted = set(server_ids)
        servers = [server for server in servers if server.id in wanted]
    now = datetime.now(UTC)
    for server in servers:
        if _tools_cache_stale(server, now):
            logger.warning(
                "MCP tools_cache 已过期,建议在设置页重新测试",
                server=server.name,
                last_checked_at=(
                    server.last_checked_at.isoformat()
                    if server.last_checked_at is not None
                    else None
                ),
            )
        if pool is None:
            logger.warning(
                "stdio MCP 已跳过:沙箱未启用(mcp_stdio_enabled/sandbox_enabled)",
                server=server.name,
            )
            continue
        slug = _slug(server.name)
        for tool in server.tools_cache or []:
            wrapped = _wrap_tool(tool)
            if not wrapped.name or not _allowed(server, wrapped.name):
                continue
            specs.append(
                ToolSpec(
                    name=f"mcp__{slug}__{wrapped.name}",
                    description=wrapped.description or f"MCP {server.name} 工具",
                    parameters=wrapped.input_schema or {"type": "object"},
                    handler=_make_stdio_handler(
                        account_id, server, wrapped.name, secret, pool
                    ),
                    risk=_tool_risk(server, wrapped),
                )
            )
    return specs


async def resolve_selected(
    session: AsyncSession, account_id: str, server_ids: Sequence[str]
) -> list[Any]:
    """解析用户显式引用的 MCP server:去重保序,未知 404、停用 409。

    在消息落库前调用:引用不合法就整条消息不落,不留半残引用。远程 HTTP 连接
    取自 connector-service 目录,本地表只查 stdio。
    """
    unique = list(dict.fromkeys(server_ids))
    if not unique:
        return []
    remote = await mcp_connector.list_connections(account_id) or []
    local = await MCPServerRepository(session).list_scoped(
        account_id,
        MCPServer.id.in_(unique),
        MCPServer.transport == TRANSPORT_STDIO,
    )
    by_id: dict[str, Any] = {connection.id: connection for connection in remote}
    by_id.update({server.id: server for server in local})
    missing = [server_id for server_id in unique if server_id not in by_id]
    if missing:
        raise NotFoundError(
            "mcp.server_not_found",
            "MCP server 不存在",
            details={"mcp_server_ids": missing},
        )
    selected = [by_id[server_id] for server_id in unique]
    disabled = [server for server in selected if not server.enabled]
    if disabled:
        raise ConflictError(
            "mcp.server_disabled",
            f"MCP server 已停用:{'、'.join(server.name for server in disabled)}",
            details={"mcp_server_ids": [server.id for server in disabled]},
        )
    return selected
