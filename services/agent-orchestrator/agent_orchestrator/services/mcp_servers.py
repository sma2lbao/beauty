"""stdio MCP server 管理:列表/创建/更新/删除/测试。

HTTP MCP 连接(注册表、OAuth、工具目录与执行)已归 connector-service;本模块
只管理由 workspace-service 沙箱拉起本地进程的 stdio 型 MCP。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from common.errors import AppError, ConflictError, NotFoundError
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_orchestrator.core.config import DEFAULT_MCP_STDIO_COMMAND_ALLOWLIST
from agent_orchestrator.models.mcp import MCPServer
from agent_orchestrator.repositories import MCPServerRepository
from agent_orchestrator.schemas.mcp import (
    MCPServerCreate,
    MCPServerRead,
    MCPServerUpdate,
    MCPTestRead,
)
from agent_orchestrator.services.mcp_runtime import (
    TRANSPORT_STDIO,
    _decrypt_env,
    _encrypt_env,
    _env_keys,
    _test_stdio_server,
    _wrap_tool,
)
from agent_orchestrator.services.mcp_stdio import StdioSandboxPool


def reference_note(servers: Sequence[MCPServer]) -> str:
    """显式引用的提示词片段:告诉模型本次只能用这些 server 的工具。

    命名前缀与 tool_specs 一致(mcp__<slug>__<tool>),模型据此对号入座。
    """
    if not servers:
        return ""
    refs = "、".join(
        f"{server.name}(工具名前缀 mcp__{_slug(server.name)}__)" for server in servers
    )
    return (
        f"用户在本次消息里明确引用了 MCP server:{refs}。"
        "请优先使用这些被引用的 server 提供的工具;未列出的 MCP server 本次不可用。"
    )


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", value.lower()).strip("_") or "server"


def _to_read(server: MCPServer, secret: str) -> MCPServerRead:
    return MCPServerRead(
        id=server.id,
        name=server.name,
        transport=TRANSPORT_STDIO,
        url="",
        command=server.command,
        args=list(server.args or []),
        runtime=server.runtime or "python",
        image=server.image,
        enabled=server.enabled,
        auto_approve=bool(server.auto_approve),
        has_token=False,
        token_hint=None,
        has_env=bool(server.encrypted_env),
        env_keys=_env_keys(server, secret),
        tools_allowlist=list(server.tools_allowlist or []),
        tools=[_wrap_tool(tool) for tool in server.tools_cache or []],
        timeout_seconds=server.timeout_seconds,
        last_status=server.last_status,
        last_checked_at=server.last_checked_at,
        last_error=server.last_error,
        created_at=server.created_at,
    )


def _require_command_allowed(
    command: str | None, allowlist: Sequence[str] | None
) -> None:
    """stdio 命令白名单:只允许已知包管理/解释器入口,挡掉任意宿主机命令。"""
    allowed = sorted(allowlist or DEFAULT_MCP_STDIO_COMMAND_ALLOWLIST)
    name = (command or "").strip()
    if name not in allowed:
        raise ConflictError(
            "mcp.command_denied",
            f"stdio MCP 命令不在白名单:{name or '(空)'};允许:{', '.join(allowed)}",
        )


async def list_servers(
    session: AsyncSession, account_id: str, *, secret: str
) -> list[MCPServerRead]:
    servers = await MCPServerRepository(session).list_scoped(
        account_id, order_by=[MCPServer.created_at]
    )
    stdio = [
        server
        for server in servers
        if (server.transport or TRANSPORT_STDIO) == TRANSPORT_STDIO
    ]
    return [_to_read(server, secret) for server in stdio]


async def _require(session: AsyncSession, account_id: str, server_id: str) -> MCPServer:
    server = await MCPServerRepository(session).require_for_account(
        account_id, server_id
    )
    if (server.transport or TRANSPORT_STDIO) != TRANSPORT_STDIO:
        raise NotFoundError("mcp.server_not_found", "MCP server 不存在")
    return server


async def create_server(
    session: AsyncSession,
    account_id: str,
    data: MCPServerCreate,
    *,
    secret: str,
    allowlist: Sequence[str] | None = None,
) -> MCPServerRead:
    if getattr(data, "transport", TRANSPORT_STDIO) != TRANSPORT_STDIO:
        raise ConflictError(
            "mcp.use_connector_service",
            "HTTP MCP 连接由 connector-service 管理",
        )
    repo = MCPServerRepository(session)
    if await repo.find_by_name(account_id, data.name) is not None:
        raise ConflictError("mcp.server_exists", "同名 MCP server 已存在")
    _require_command_allowed(data.command, allowlist)
    server = MCPServer(
        account_id=account_id,
        name=data.name,
        transport=TRANSPORT_STDIO,
        # url 列非空:stdio 存空字符串
        url="",
        command=data.command,
        args=list(data.args),
        runtime=data.runtime,
        image=data.image,
        encrypted_env=_encrypt_env(secret, dict(data.env)),
        enabled=data.enabled,
        auto_approve=data.auto_approve,
        tools_allowlist=list(data.tools_allowlist),
        tools_cache=[],
        timeout_seconds=data.timeout_seconds,
    )
    await repo.add(server)
    return _to_read(server, secret)


def _safe_env(server: MCPServer, secret: str) -> dict[str, str]:
    try:
        return _decrypt_env(server, secret)
    except AppError:
        return {}


def _merged_payload(
    server: MCPServer, data: MCPServerUpdate, secret: str
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": server.name,
        "transport": TRANSPORT_STDIO,
        "command": server.command,
        "args": list(server.args or []),
        "env": _safe_env(server, secret),
        "runtime": server.runtime or "python",
        "image": server.image,
        "enabled": server.enabled,
        "auto_approve": bool(server.auto_approve),
        "tools_allowlist": list(server.tools_allowlist or []),
        "timeout_seconds": server.timeout_seconds,
    }
    for field in (
        "name",
        "command",
        "args",
        "env",
        "runtime",
        "image",
        "enabled",
        "auto_approve",
        "tools_allowlist",
        "timeout_seconds",
    ):
        value = getattr(data, field)
        if value is not None:
            payload[field] = value
    return payload


def _validation_message(exc: ValidationError) -> str:
    parts: list[str] = []
    for error in exc.errors():
        text = str(error.get("msg") or "").removeprefix("Value error, ").strip()
        if text:
            parts.append(text)
    return ";".join(parts)[:500] or "MCP 配置不合法"


async def update_server(
    session: AsyncSession,
    account_id: str,
    server_id: str,
    data: MCPServerUpdate,
    *,
    secret: str,
    allowlist: Sequence[str] | None = None,
) -> MCPServerRead:
    server = await _require(session, account_id, server_id)
    try:
        merged = MCPServerCreate.model_validate(_merged_payload(server, data, secret))
    except ValidationError as exc:
        raise AppError("mcp.invalid_config", _validation_message(exc)) from exc
    if data.name is not None:
        duplicate = await MCPServerRepository(session).find_by_name(
            account_id, data.name
        )
        if duplicate is not None and duplicate.id != server.id:
            raise ConflictError("mcp.server_exists", "同名 MCP server 已存在")
        server.name = data.name
    _require_command_allowed(merged.command, allowlist)
    server.transport = TRANSPORT_STDIO
    server.url = ""
    server.command = merged.command
    server.args = list(merged.args)
    server.runtime = merged.runtime
    server.image = merged.image
    # env 是整体替换语义(传 {} 即清空);未传时保留原密文,避免密钥轮换时误清
    if data.env is not None:
        server.encrypted_env = _encrypt_env(secret, dict(data.env))
    if data.enabled is not None:
        server.enabled = data.enabled
    if data.auto_approve is not None:
        server.auto_approve = data.auto_approve
    if data.tools_allowlist is not None:
        server.tools_allowlist = list(data.tools_allowlist)
    if data.timeout_seconds is not None:
        server.timeout_seconds = data.timeout_seconds
    await session.flush()
    return _to_read(server, secret)


async def delete_server(session: AsyncSession, account_id: str, server_id: str) -> None:
    server = await _require(session, account_id, server_id)
    await MCPServerRepository(session).delete(server)


async def test_server(
    session: AsyncSession,
    account_id: str,
    server_id: str,
    *,
    secret: str,
    pool: StdioSandboxPool | None = None,
) -> MCPTestRead:
    server = await _require(session, account_id, server_id)
    now = datetime.now(UTC)
    return await _test_stdio_server(account_id, server, secret, pool, now)
