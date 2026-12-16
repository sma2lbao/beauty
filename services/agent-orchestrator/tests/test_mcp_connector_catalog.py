"""Host 从 connector-service 目录装配 HTTP MCP 工具与校验显式引用。"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from agent_orchestrator.services import mcp as mcp_service
from agent_orchestrator.services import mcp_connector
from agent_orchestrator.services.tools import ToolRisk
from common.errors import ConflictError, NotFoundError

ACCOUNT = "a-1"
SECRET = "internal-secret"


def _connections_payload() -> dict:
    return {
        "connections": [
            {
                "id": "c1",
                "name": "Demo Server",
                "url": "https://mcp.example/mcp",
                "enabled": True,
                "auto_approve": False,
                "tools_allowlist": ["echo", "write", "trusted", "unknown"],
                "timeout_seconds": 5,
                "tools": [
                    {
                        "name": "echo",
                        "description": "回显",
                        "input_schema": {"type": "object"},
                        "annotations": {"readOnlyHint": True},
                    },
                    {
                        "name": "write",
                        "description": "写",
                        "input_schema": {},
                        "annotations": {"destructiveHint": True},
                    },
                    {
                        "name": "trusted",
                        "description": "信任",
                        "input_schema": {},
                        "annotations": {},
                    },
                    {
                        "name": "unknown",
                        "description": "未注释",
                        "input_schema": {},
                        "annotations": {},
                    },
                    {
                        "name": "blocked",
                        "description": "不在白名单",
                        "input_schema": {},
                        "annotations": {"readOnlyHint": True},
                    },
                ],
            },
            {
                "id": "c2",
                "name": "Disabled",
                "url": "https://mcp.example/off",
                "enabled": False,
                "auto_approve": True,
                "tools_allowlist": [],
                "tools": [{"name": "secret_tool", "input_schema": {}}],
            },
        ]
    }


def _transport(handler) -> httpx.MockTransport:
    return httpx.MockTransport(handler)


def _configure(transport: httpx.AsyncBaseTransport) -> None:
    mcp_connector.configure_connector_mcp(
        base_url="http://connector.local",
        internal_secret=SECRET,
        timeout_seconds=5,
        transport=transport,
    )


def _reset() -> None:
    mcp_connector.reset_connector_mcp()


class _NoLocalServers:
    def __init__(self, session) -> None:
        pass

    async def list_scoped(self, *args, **kwargs):
        return []


async def _scenario_tool_specs(monkeypatch) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.method == "GET" and request.url.path.endswith(
            "/internal/mcp/connections"
        ):
            assert request.headers["X-Internal-Secret"] == SECRET
            assert request.headers["X-Account-Id"] == ACCOUNT
            return httpx.Response(200, json=_connections_payload())
        if request.url.path.endswith("/internal/mcp/connections/c1/execute"):
            body = json.loads(request.content)
            if body["tool"] == "echo":
                return httpx.Response(
                    200,
                    json={
                        "ok": True,
                        "text": f"echo:{body['arguments'].get('text')}",
                        "connection_id": "c1",
                    },
                )
            return httpx.Response(
                200,
                json={
                    "ok": False,
                    "error": {
                        "code": "connector.mcp_auth_required",
                        "message": "需要授权",
                    },
                },
            )
        return httpx.Response(404)

    _configure(_transport(handler))
    monkeypatch.setattr(mcp_service, "MCPServerRepository", _NoLocalServers)
    try:
        specs = await mcp_service.tool_specs(None, ACCOUNT, secret="x")
        by_name = {spec.name: spec for spec in specs}
        assert list(by_name) == [
            "mcp__demo_server__echo",
            "mcp__demo_server__write",
            "mcp__demo_server__trusted",
            "mcp__demo_server__unknown",
        ]
        assert by_name["mcp__demo_server__echo"].risk is ToolRisk.READ
        assert by_name["mcp__demo_server__write"].risk is ToolRisk.DANGER
        assert by_name["mcp__demo_server__trusted"].risk is ToolRisk.DANGER
        assert by_name["mcp__demo_server__unknown"].risk is ToolRisk.DANGER
        assert (
            await by_name["mcp__demo_server__echo"].handler({"text": "hi"}) == "echo:hi"
        )

        auth_error = await by_name["mcp__demo_server__write"].handler({})
        assert json.loads(auth_error)["code"] == "mcp.auth_required"

        # 显式引用:连接 c1 合法;停用的 c2 拒绝;未知 id 404。
        selected = await mcp_service.resolve_selected(None, ACCOUNT, ["c1"])
        assert [item.id for item in selected] == ["c1"]
        with pytest.raises(ConflictError):
            await mcp_service.resolve_selected(None, ACCOUNT, ["c2"])
        with pytest.raises(NotFoundError):
            await mcp_service.resolve_selected(None, ACCOUNT, ["nope"])
    finally:
        _reset()


def test_connector_catalog_tool_specs_and_selection(monkeypatch) -> None:
    asyncio.run(_scenario_tool_specs(monkeypatch))


async def test_connector_catalog_failure_degrades_without_http_tools(
    monkeypatch,
) -> None:
    _configure(_transport(lambda request: httpx.Response(503, json={"code": "down"})))
    monkeypatch.setattr(mcp_service, "MCPServerRepository", _NoLocalServers)
    try:
        assert await mcp_service.tool_specs(None, ACCOUNT, secret="x") == []
    finally:
        _reset()
