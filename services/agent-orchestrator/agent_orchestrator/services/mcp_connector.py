"""connector-service 出站 MCP 目录与执行客户端(Host 工具装配用)。

HTTP MCP 连接的注册表、OAuth、token 与出站执行都在 connector-service;
orchestrator 只在装配工具面时读取连接/工具元数据,并在调用工具时把
(account_id, connection_id, tool_name, arguments) 转给它。stdio 连接仍由
本进程通过 workspace-service 沙箱执行,不经过这里。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx
from common.logging import get_logger
from common.security.internal_secret import ACCOUNT_HEADER, SECRET_HEADER

from agent_orchestrator.schemas.mcp import MCPToolRead

logger = get_logger(__name__)

CONNECTIONS_PATH = "/v1/internal/mcp/connections"
EXECUTE_PATH = "/v1/internal/mcp/connections/{connection_id}/execute"

#: 出站执行面配置:None 表示未启用 connector 目录(走本地 legacy 实现/无 HTTP)
_BASE_URL: str | None = None
_SECRET: str = ""
_TRANSPORT: httpx.AsyncBaseTransport | None = None
_TIMEOUT: float = 15.0


def configure_connector_mcp(
    *,
    base_url: str | None,
    internal_secret: str | None,
    timeout_seconds: float = 15.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> None:
    """配置 connector-service 目录/执行位置;缺凭证时保持关闭。"""
    global _BASE_URL, _SECRET, _TRANSPORT, _TIMEOUT
    _BASE_URL = base_url.rstrip("/") if base_url and internal_secret else None
    _SECRET = internal_secret or ""
    _TRANSPORT = transport
    _TIMEOUT = timeout_seconds


def reset_connector_mcp() -> None:
    """复位进程级配置(容器关停时调用,避免测试/多实例之间串配置)。"""
    global _BASE_URL, _SECRET, _TRANSPORT, _TIMEOUT
    _BASE_URL = None
    _SECRET = ""
    _TRANSPORT = None
    _TIMEOUT = 15.0


def connector_enabled() -> bool:
    """是否启用 connector-service 作为 HTTP MCP 的连接与目录来源。"""
    return bool(_BASE_URL and _SECRET)


@dataclass(frozen=True)
class RemoteMCPConnection:
    """connector-service 连接元数据在 Host 侧的只读视图(不含任何密文)。"""

    id: str
    name: str
    url: str
    enabled: bool
    auto_approve: bool
    tools_allowlist: list[str] = field(default_factory=list)
    tools: list[MCPToolRead] = field(default_factory=list)
    timeout_seconds: int = 10


def _tool_from_payload(raw: Any) -> MCPToolRead | None:
    if not isinstance(raw, dict):
        return None
    name = str(raw.get("name") or "")
    if not name:
        return None
    schema = raw.get("input_schema") or raw.get("inputSchema") or {}
    annotations = raw.get("annotations")
    return MCPToolRead(
        name=name,
        description=str(raw.get("description") or ""),
        input_schema=schema if isinstance(schema, dict) else {},
        annotations=annotations if isinstance(annotations, dict) else {},
    )


def _connection_from_payload(raw: Any) -> RemoteMCPConnection | None:
    if not isinstance(raw, dict):
        return None
    connection_id = str(raw.get("id") or "")
    name = str(raw.get("name") or "")
    if not connection_id or not name:
        return None
    raw_tools = raw.get("tools")
    tools = (
        [
            tool
            for tool in (_tool_from_payload(item) for item in (raw_tools or []))
            if tool is not None
        ]
        if isinstance(raw_tools, list)
        else []
    )
    allowlist = raw.get("tools_allowlist")
    try:
        timeout = int(raw.get("timeout_seconds") or 10)
    except (TypeError, ValueError):
        timeout = 10
    return RemoteMCPConnection(
        id=connection_id,
        name=name,
        url=str(raw.get("url") or ""),
        enabled=bool(raw.get("enabled", True)),
        auto_approve=bool(raw.get("auto_approve")),
        tools_allowlist=[str(item) for item in allowlist]
        if isinstance(allowlist, list)
        else [],
        tools=tools,
        timeout_seconds=timeout,
    )


async def list_connections(
    account_id: str,
) -> list[RemoteMCPConnection] | None:
    """拉取账号的 MCP 连接目录;未启用或失败返回 None(调用方降级)。"""
    if not connector_enabled():
        return []
    assert _BASE_URL is not None
    try:
        async with httpx.AsyncClient(
            base_url=_BASE_URL,
            timeout=_TIMEOUT,
            transport=_TRANSPORT,
        ) as client:
            response = await client.get(
                CONNECTIONS_PATH,
                headers={
                    SECRET_HEADER: _SECRET,
                    ACCOUNT_HEADER: account_id,
                },
            )
    except httpx.HTTPError as exc:
        logger.warning(
            "mcp connector connections unreachable",
            account_id=account_id,
            error=f"{type(exc).__name__}: {exc}",
        )
        return None
    if response.status_code != 200:
        logger.warning(
            "mcp connector connections rejected",
            account_id=account_id,
            status_code=response.status_code,
        )
        return None
    try:
        payload = response.json()
    except ValueError:
        logger.warning("mcp connector connections bad json", account_id=account_id)
        return None
    raw_connections = payload.get("connections") if isinstance(payload, dict) else None
    if not isinstance(raw_connections, list):
        return None
    connections = [
        connection
        for connection in (_connection_from_payload(item) for item in raw_connections)
        if connection is not None
    ]
    return connections


async def execute_connection_tool(
    account_id: str,
    connection_id: str,
    tool_name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """执行指定连接上的工具;返回 connector-service 的工具信封。"""
    if not connector_enabled():
        raise RuntimeError("connector-service MCP runtime 未配置")
    assert _BASE_URL is not None
    path = EXECUTE_PATH.format(connection_id=connection_id)
    async with httpx.AsyncClient(
        base_url=_BASE_URL,
        timeout=_TIMEOUT,
        transport=_TRANSPORT,
    ) as client:
        response = await client.post(
            path,
            json={"tool": tool_name, "arguments": arguments},
            headers={
                SECRET_HEADER: _SECRET,
                ACCOUNT_HEADER: account_id,
            },
        )
    try:
        body = response.json()
    except ValueError:
        body = None
    if response.status_code >= 400 or not isinstance(body, dict):
        message = ""
        if isinstance(body, dict):
            message = str(body.get("message") or "")
        raise RuntimeError(message or f"connector-service 返回 {response.status_code}")
    return body


def json_error(error: str, **extra: Any) -> str:
    """统一工具错误回喂文本。"""
    return json.dumps({"error": error, **extra}, ensure_ascii=False)
