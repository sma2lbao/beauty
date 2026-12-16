"""stdio MCP 运行时:env 加解密、probe 请求、测试与 handler 装配。

HTTP MCP 的协议客户端/OAuth 已迁到 connector-service(见 mcp_connector.py);
本模块只保留 stdio 型 MCP 经 workspace-service 沙箱执行的机制。
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from typing import Any

from common.errors import AppError
from common.logging import get_logger

from agent_orchestrator.models.mcp import MCPServer
from agent_orchestrator.schemas.mcp import MCPTestRead, MCPToolRead
from agent_orchestrator.services.mcp_crypto import decrypt_token, encrypt_token
from agent_orchestrator.services.mcp_stdio import StdioSandboxPool
from agent_orchestrator.services.tool_context import current_tool_context

logger = get_logger(__name__)

TRANSPORT_HTTP = "http"
TRANSPORT_STDIO = "stdio"


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", value.lower()).strip("_") or "server"


def _wrap_tool(tool: dict[str, Any]) -> MCPToolRead:
    schema = tool.get("inputSchema") or tool.get("input_schema") or {}
    annotations = tool.get("annotations")
    return MCPToolRead(
        name=str(tool.get("name") or ""),
        description=str(tool.get("description") or ""),
        input_schema=schema if isinstance(schema, dict) else {},
        # 只保留对象形状:非 dict 的 annotations 一律忽略(MCP 契约是对象)
        annotations=annotations if isinstance(annotations, dict) else {},
    )


def _encrypt_env(secret: str, env: dict[str, str]) -> str | None:
    """env 整体加密成一段密文(空 env 不落库,读端自然 has_env=False)。"""
    if not env:
        return None
    return encrypt_token(secret, json.dumps(env, ensure_ascii=False))


def _decrypt_env(server: MCPServer, secret: str) -> dict[str, str]:
    if not server.encrypted_env:
        return {}
    try:
        value = json.loads(decrypt_token(secret, server.encrypted_env))
    except (AppError, ValueError) as exc:
        raise AppError("mcp.env_unreadable", "MCP env 无法解密") from exc
    if not isinstance(value, dict):
        raise AppError("mcp.env_unreadable", "MCP env 不是 JSON 对象")
    return {str(key): str(item) for key, item in value.items()}


def _env_keys(server: MCPServer, secret: str) -> list[str]:
    """读端只暴露 key 名;解密失败(密钥轮换)降级为空,不泄漏也不 500。"""
    try:
        return sorted(_decrypt_env(server, secret))
    except AppError:
        return []


def _cache_tools(server: MCPServer, tools: list[MCPToolRead]) -> None:
    server.tools_cache = [
        {
            "name": tool.name,
            "description": tool.description,
            "inputSchema": tool.input_schema,
            "annotations": dict(tool.annotations or {}),
        }
        for tool in tools
    ]


def _stdio_request(
    server: MCPServer,
    secret: str,
    *,
    action: str,
    tool: str | None = None,
    arguments: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """probe 的输入契约:{command, args, env, timeout, action, tool?, arguments?}。"""
    request: dict[str, Any] = {
        "command": server.command or "",
        "args": list(server.args or []),
        "env": _decrypt_env(server, secret),
        "timeout": int(server.timeout_seconds or 10),
        "action": action,
    }
    if tool is not None:
        request["tool"] = tool
        request["arguments"] = arguments or {}
    return request


async def _test_stdio_server(
    account_id: str,
    server: MCPServer,
    secret: str,
    pool: StdioSandboxPool | None,
    now: datetime,
) -> MCPTestRead:
    """临时沙箱上跑一次 tools/list:成功刷新 tools_cache,失败只记 last_error。"""
    if pool is None:
        detail = "stdio MCP 需要启用沙箱(mcp_stdio_enabled + sandbox_enabled)"
        server.last_status = "error"
        server.last_error = detail
        server.last_checked_at = now
        return MCPTestRead(ok=False, detail=detail, tools=[])
    key = f"test:{server.id}:{uuid.uuid4().hex}"
    try:
        result = await pool.run(
            account_id,
            key,
            server,
            _stdio_request(server, secret, action="tools/list"),
        )
        raw_tools = result.get("tools") if isinstance(result, dict) else None
        tools = [_wrap_tool(tool) for tool in raw_tools or [] if isinstance(tool, dict)]
        _cache_tools(server, tools)
        server.last_status = "ok"
        server.last_error = None
        server.last_checked_at = now
        return MCPTestRead(
            ok=True, detail=f"连接成功，发现 {len(tools)} 个工具", tools=tools
        )
    except Exception as exc:  # noqa: BLE001 - 测试端点必须返回可读失败
        server.last_status = "error"
        server.last_error = f"{type(exc).__name__}: {exc}"[:500]
        server.last_checked_at = now
        return MCPTestRead(ok=False, detail=server.last_error, tools=[])
    finally:
        await pool.release(account_id, key)


def _allowed(server: MCPServer, tool_name: str) -> bool:
    allowlist = list(server.tools_allowlist or [])
    return not allowlist or tool_name in allowlist


def _content_text(result: dict[str, Any]) -> str:
    """tools/call 的 result → 回喂文本。"""
    if result.get("isError"):
        return json.dumps(
            {"error": "MCP 工具返回错误", "content": result.get("content")},
            ensure_ascii=False,
        )
    content = result.get("content")
    if isinstance(content, list):
        texts = [
            str(item.get("text"))
            for item in content
            if isinstance(item, dict) and item.get("text") is not None
        ]
        if texts:
            return "\n".join(texts)
    return json.dumps(result, ensure_ascii=False)


def _make_stdio_handler(
    account_id: str,
    server: MCPServer,
    tool_name: str,
    secret: str,
    pool: StdioSandboxPool | None,
):
    """stdio 工具 handler:按调用上下文(对话/run)选沙箱,失败回喂错误文本。"""

    async def handler(args: dict[str, Any]) -> str:
        if pool is None:  # 防御:tool_specs 已过滤,理论上到不了这里
            return json.dumps({"error": "stdio MCP 需要启用沙箱"}, ensure_ascii=False)
        context = current_tool_context()
        scope = context.sandbox_scope if context is not None else "anonymous"
        key = f"{scope}:{server.id}"
        try:
            result = await pool.run(
                account_id,
                key,
                server,
                _stdio_request(
                    server,
                    secret,
                    action="tools/call",
                    tool=tool_name,
                    arguments=args,
                ),
            )
        except Exception as exc:  # noqa: BLE001 - 工具失败回喂错误文本
            return json.dumps(
                {"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False
            )
        return _content_text(result)

    return handler
