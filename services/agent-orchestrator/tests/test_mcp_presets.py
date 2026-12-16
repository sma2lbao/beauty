"""MCP 预设只读前缀与工具粒度风险分级(Host 侧)。"""

from __future__ import annotations

import asyncio

import pytest
from agent_orchestrator.models.mcp import MCPServer
from agent_orchestrator.services import mcp as mcp_service
from agent_orchestrator.services import mcp_runtime
from agent_orchestrator.services.mcp import _tool_risk
from agent_orchestrator.services.mcp_presets import (
    NOTION_MCP_URL,
    preset_for_url,
)
from agent_orchestrator.services.tools import ToolRisk

OTHER_MCP_URL = "http://mcp.example.com/mcp"


def _server(url: str = OTHER_MCP_URL, *, auto_approve: bool = False) -> MCPServer:
    return MCPServer(
        account_id="t",
        name="Demo",
        url=url,
        transport="stdio",
        enabled=True,
        auto_approve=auto_approve,
        tools_allowlist=[],
        tools_cache=[],
        timeout_seconds=2,
    )


def test_preset_url_lookup_ignores_whitespace_and_trailing_slash() -> None:
    preset = preset_for_url(f"  {NOTION_MCP_URL}/ ")
    assert preset is not None and preset.key == "notion"
    assert "notion-search" in preset.read_prefixes
    assert "notion-create-pages" not in preset.read_prefixes
    assert preset_for_url(OTHER_MCP_URL) is None
    assert preset_for_url(None) is None
    assert preset_for_url("") is None


@pytest.mark.parametrize(
    ("url", "tool_name", "annotations", "auto_approve", "expected"),
    [
        # 1. destructiveHint 压过一切
        (
            NOTION_MCP_URL,
            "notion-search",
            {"destructiveHint": True},
            True,
            ToolRisk.DANGER,
        ),
        # 2. 服务端声明只读
        (OTHER_MCP_URL, "echo", {"readOnlyHint": True}, False, ToolRisk.READ),
        # 3. 预设只读前缀兜底
        (NOTION_MCP_URL, "notion-search", {}, False, ToolRisk.READ),
        # 4. 预设 url 的写工具 + 账号信任 → WRITE
        (NOTION_MCP_URL, "notion-create-pages", {}, True, ToolRisk.WRITE),
        # 5. 非预设 server + 信任 → WRITE
        (OTHER_MCP_URL, "echo", {}, True, ToolRisk.WRITE),
        # 6. 非法破坏性注解不被 auto_approve 压过
        (OTHER_MCP_URL, "echo", {"destructiveHint": True}, True, ToolRisk.DANGER),
        # 7. 无注解 + 未信任 → DANGER
        (OTHER_MCP_URL, "echo", {}, False, ToolRisk.DANGER),
    ],
)
def test_tool_risk_granularity(
    url: str,
    tool_name: str,
    annotations: dict,
    auto_approve: bool,
    expected: ToolRisk,
) -> None:
    wrapped = mcp_runtime._wrap_tool(
        {"name": tool_name, "inputSchema": {}, "annotations": annotations}
    )
    server = _server(url, auto_approve=auto_approve)
    assert _tool_risk(server, wrapped) is expected


def test_wrap_tool_ignores_non_dict_annotations() -> None:
    wrapped = mcp_runtime._wrap_tool({"name": "echo", "annotations": "nope"})
    assert wrapped.annotations == {}


def test_tool_specs_risk_from_annotations(monkeypatch) -> None:
    server = _server()
    server.tools_cache = [
        {
            "name": "echo",
            "description": "",
            "inputSchema": {},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "danger",
            "description": "",
            "inputSchema": {},
            "annotations": {"destructiveHint": True},
        },
        {"name": "write", "description": "", "inputSchema": {}},
    ]

    class FakeRepo:
        def __init__(self, session) -> None:
            pass

        async def list_scoped(self, *args, **kwargs):
            return [server]

    monkeypatch.setattr(mcp_service, "MCPServerRepository", FakeRepo)

    from tests.support.mcp_stdio import FakePool

    async def scenario() -> list:
        return await mcp_service.tool_specs(  # type: ignore[arg-type]
            None, "t", secret="x", pool=FakePool()
        )

    specs = asyncio.run(scenario())
    risks = {spec.name: spec.risk for spec in specs}
    assert risks == {
        "mcp__demo__echo": ToolRisk.READ,
        "mcp__demo__danger": ToolRisk.DANGER,
        "mcp__demo__write": ToolRisk.DANGER,
    }
    confirmations = {spec.name: spec.requires_confirmation for spec in specs}
    assert confirmations["mcp__demo__echo"] is False
    assert confirmations["mcp__demo__write"] is True
