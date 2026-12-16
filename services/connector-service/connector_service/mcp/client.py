"""基于官方 MCP SDK 的出站 HTTP 客户端。

连接器服务只负责协议执行面:地址校验、HTTP 传输、版本协商、工具目录与调用。
凭证由调用方(控制面)按请求传入,这里不落库、不读账号表。
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx2
from common.errors import AppError
from common.logging import get_logger
from mcp.client.client import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import Implementation

from connector_service.mcp.guard import assert_url_allowed

logger = get_logger(__name__)


class MCPClientError(AppError):
    """出站 MCP 连接或协议错误。"""


class MCPAuthRequired(MCPClientError):
    """目标 MCP Server 返回 401:需要控制面刷新或重新授权。"""

    def __init__(self, message: str = "MCP 服务端要求授权(HTTP 401)") -> None:
        super().__init__("connector.mcp_auth_required", message)


@dataclass(frozen=True, slots=True)
class MCPTarget:
    url: str
    token: str | None = None
    protocol_version: str = "auto"
    timeout_seconds: float = 10.0


@dataclass(slots=True)
class _AuthProbe:
    status_code: int | None = None
    challenge: str | None = None


def normalize_protocol_version(protocol_version: str | None) -> str:
    """项目协议配置 -> 规范化值。"""
    value = (protocol_version or "auto").strip()
    if value in {"auto", "2025-03-26", "2026-07-28"}:
        return value
    raise AppError(
        "connector.mcp_protocol_invalid",
        f"不支持的 MCP 协议版本:{protocol_version}",
    )


def _mode(protocol_version: str) -> str:
    """项目协议配置 -> SDK mode。"""
    value = normalize_protocol_version(protocol_version)
    if value == "auto":
        return "auto"
    if value == "2025-03-26":
        return "legacy"
    return "2026-07-28"


class _Transport:
    """把预配置的 httpx2 client 交给官方 Streamable HTTP transport。"""

    def __init__(
        self,
        url: str,
        http_client: httpx2.AsyncClient,
        *,
        terminate_on_close: bool = True,
    ) -> None:
        self._cm = streamable_http_client(
            url,
            http_client=http_client,
            terminate_on_close=terminate_on_close,
        )

    async def __aenter__(self) -> Any:
        return await self._cm.__aenter__()

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> Any:
        return await self._cm.__aexit__(exc_type, exc, tb)


@asynccontextmanager
async def open_client(
    target: MCPTarget,
    *,
    http_transport: httpx2.AsyncBaseTransport | None = None,
    allowed_hosts: tuple[str, ...] = (),
):
    """打开一个 MCP 会话;同一会话内可重复 list/call。"""
    await assert_url_allowed(target.url, allowed_hosts=allowed_hosts)
    probe = _AuthProbe()
    headers: dict[str, str] = {"Accept": "application/json, text/event-stream"}
    if target.token:
        headers["Authorization"] = f"Bearer {target.token}"

    async def _capture(response: httpx2.Response) -> None:
        if response.status_code == 401:
            probe.status_code = 401
            probe.challenge = response.headers.get("www-authenticate")

    async with httpx2.AsyncClient(
        timeout=target.timeout_seconds,
        transport=http_transport,
        headers=headers,
        follow_redirects=False,
        trust_env=False,
        event_hooks={"response": [_capture]},
    ) as http_client:
        transport = _Transport(target.url, http_client, terminate_on_close=False)
        try:
            async with Client(
                transport,
                mode=_mode(target.protocol_version),
                read_timeout_seconds=target.timeout_seconds,
                client_info=Implementation(
                    name="beauty-moon-connector", version="0.1.0"
                ),
            ) as client:
                yield client
        except MCPAuthRequired:
            raise
        except Exception as exc:  # noqa: BLE001 - 统一翻译给控制面
            if probe.status_code == 401:
                raise MCPAuthRequired() from exc
            logger.warning(
                "mcp.connector.request_failed",
                url=target.url,
                error=f"{type(exc).__name__}: {exc}",
            )
            raise MCPClientError(
                "connector.mcp_request_failed",
                f"MCP 请求失败:{type(exc).__name__}: {exc}",
            ) from exc


def _tool_dict(tool: Any) -> dict[str, Any]:
    if hasattr(tool, "model_dump"):
        data = tool.model_dump(by_alias=True, exclude_none=True)
    elif isinstance(tool, dict):
        data = dict(tool)
    else:
        data = {}
    annotations = data.get("annotations")
    return {
        "name": str(data.get("name") or ""),
        "title": str(data.get("title") or data.get("name") or ""),
        "description": str(data.get("description") or ""),
        "input_schema": data.get("inputSchema") or data.get("input_schema") or {},
        "output_schema": data.get("outputSchema") or data.get("output_schema"),
        "annotations": annotations if isinstance(annotations, dict) else {},
    }


async def list_tools(
    target: MCPTarget,
    *,
    http_transport: httpx2.AsyncBaseTransport | None = None,
    allowed_hosts: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    """连接目标 Server 并返回 tools/list 的规范化结果。"""
    async with open_client(
        target, http_transport=http_transport, allowed_hosts=allowed_hosts
    ) as client:
        result = await client.list_tools()
    tools = getattr(result, "tools", None) or []
    return [_tool_dict(tool) for tool in tools]


def normalize_result(result: Any) -> dict[str, Any]:
    """把 SDK CallToolResult 规范化为跨服务传输结构。"""
    content = getattr(result, "content", None) or []
    blocks: list[dict[str, Any]] = []
    texts: list[str] = []
    for block in content:
        if hasattr(block, "model_dump"):
            item = block.model_dump(by_alias=True, exclude_none=True)
        elif isinstance(block, dict):
            item = dict(block)
        else:
            item = {"type": "text", "text": str(block)}
        blocks.append(item)
        if item.get("type") == "text" and item.get("text") is not None:
            texts.append(str(item["text"]))
    structured = getattr(result, "structured_content", None)
    is_error = bool(getattr(result, "is_error", False))
    if is_error:
        text = json.dumps(
            {"error": "MCP 工具返回错误", "content": blocks},
            ensure_ascii=False,
        )
    elif texts:
        text = "\n".join(texts)
    else:
        text = json.dumps(
            {"content": blocks, "structuredContent": structured},
            ensure_ascii=False,
        )
    return {
        "is_error": is_error,
        "text": text,
        "structured_content": structured,
        "content_blocks": blocks,
    }


async def call_tool(
    target: MCPTarget,
    *,
    tool_name: str,
    arguments: dict[str, Any],
    http_transport: httpx2.AsyncBaseTransport | None = None,
    allowed_hosts: tuple[str, ...] = (),
) -> dict[str, Any]:
    """连接目标 Server 并调用一个工具,返回规范化结果。"""
    async with open_client(
        target, http_transport=http_transport, allowed_hosts=allowed_hosts
    ) as client:
        result = await client.call_tool(tool_name, arguments)
    return normalize_result(result)
