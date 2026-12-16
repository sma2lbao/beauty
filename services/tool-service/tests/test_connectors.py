"""连接器工具面:目录 TTL 缓存与降级(零网络)。"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from common.security.internal_secret import ACCOUNT_HEADER, SECRET_HEADER
from common.tools import ExecutorKind

from tests.connectors_support import (
    DEMO_TOOL,
    SECRET,
    FakeConnectorService,
    demo_payload,
    make_gateway,
)

# ---- 目录:TTL 缓存与降级 ------------------------------------------------


async def test_tools_fetches_catalog_once_per_account() -> None:
    service = FakeConnectorService()
    gateway = make_gateway(service)

    first = await gateway.tools("t-1")
    second = await gateway.tools("t-1")
    other = await gateway.tools("t-2")

    assert [tool.name for tool in first] == ["Demo__read_document"]
    assert second == first
    assert [tool.name for tool in other] == ["Demo__read_document"]
    # 同账号命中缓存,跨账号各自拉取。
    assert len(service.catalog_requests()) == 2
    first_request, second_request = service.catalog_requests()
    assert first_request.headers[SECRET_HEADER] == SECRET
    assert first_request.headers[ACCOUNT_HEADER] == "t-1"
    assert second_request.headers[ACCOUNT_HEADER] == "t-2"
    await gateway.aclose()


async def test_tools_refetches_after_ttl() -> None:
    service = FakeConnectorService()
    gateway = make_gateway(service, ttl_seconds=0.0)

    await gateway.tools("t-1")
    await gateway.tools("t-1")

    assert len(service.catalog_requests()) == 2
    await gateway.aclose()


async def test_disabled_gateway_returns_empty() -> None:
    service = FakeConnectorService()
    gateway = make_gateway(service, secret="")

    assert gateway.enabled is False
    assert await gateway.tools("t-1") == ()
    assert await gateway.find("t-1", "Demo__read_document") is None
    assert service.requests == []
    await gateway.aclose()


@pytest.mark.parametrize(
    "configure",
    [
        lambda s: setattr(s, "catalog_status", 500),
        lambda s: setattr(s, "catalog_status", 401),
        lambda s: setattr(s, "catalog_body", "not-json"),
        lambda s: setattr(s, "catalog_body", {"tools": "nope"}),
        lambda s: setattr(s, "catalog_raise", httpx.ConnectError("refused")),
    ],
)
async def test_catalog_failure_degrades_to_empty(configure: Any) -> None:
    service = FakeConnectorService()
    configure(service)
    gateway = make_gateway(service)

    assert await gateway.tools("t-1") == ()
    await gateway.aclose()


async def test_catalog_failure_is_not_cached() -> None:
    service = FakeConnectorService()
    service.catalog_status = 503
    gateway = make_gateway(service)

    assert await gateway.tools("t-1") == ()
    service.catalog_status = 200
    assert [tool.name for tool in await gateway.tools("t-1")] == ["Demo__read_document"]
    assert len(service.catalog_requests()) == 2
    await gateway.aclose()


async def test_catalog_skips_malformed_and_wrong_executor() -> None:
    service = FakeConnectorService()
    service.catalog_body = {
        "tools": [
            {"name": "broken"},
            demo_payload(name="Sandboxish", executor="sandbox"),
            demo_payload(name="Demo__list_files"),
            demo_payload(),
        ]
    }
    gateway = make_gateway(service)

    tools = await gateway.tools("t-1")

    assert [tool.name for tool in tools] == [
        "Demo__list_files",
        "Demo__read_document",
    ]
    assert tools[0].executor is ExecutorKind.CONNECTOR
    assert tools[0].connector == {"provider": "demo"}
    await gateway.aclose()


async def test_find_matches_by_name() -> None:
    service = FakeConnectorService()
    gateway = make_gateway(service)

    found = await gateway.find("t-1", "Demo__read_document")
    missing = await gateway.find("t-1", "Demo__nope")

    assert found == DEMO_TOOL
    assert missing is None
    await gateway.aclose()


def mcp_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": "mcp__demo_mcp__echo",
        "server_id": "conn-1",
        "server_name": "Demo MCP",
        "tool_name": "echo",
        "description": "Echo over MCP",
        "input_schema": {"type": "object"},
        "output_schema": None,
        "annotations": {"readOnlyHint": True},
        "auto_approve": False,
        "timeout_seconds": 7.0,
    }
    payload.update(overrides)
    return payload


async def test_tools_aggregate_mcp_entries_with_risk_grading() -> None:
    from common.tools import ToolRisk

    service = FakeConnectorService()
    service.mcp_catalog_status = 200
    service.mcp_catalog_body = {
        "tools": [
            mcp_payload(),
            mcp_payload(
                name="mcp__demo_mcp__write",
                tool_name="write",
                annotations={"destructiveHint": True},
                auto_approve=True,
            ),
            mcp_payload(
                name="mcp__demo_mcp__trusted",
                tool_name="trusted",
                annotations={},
                auto_approve=True,
            ),
            mcp_payload(
                name="mcp__demo_mcp__unknown",
                tool_name="unknown",
                annotations={},
                auto_approve=False,
            ),
            mcp_payload(
                name="mcp__demo_mcp__preset_read",
                tool_name="preset_read",
                annotations={},
                auto_approve=False,
                preset_read_only=True,
            ),
            {"name": "broken", "server_id": "conn-1"},
        ]
    }
    gateway = make_gateway(service)

    tools = await gateway.tools("t-1")
    by_name = {tool.name: tool for tool in tools}

    assert [tool.name for tool in tools] == [
        "Demo__read_document",
        "mcp__demo_mcp__echo",
        "mcp__demo_mcp__write",
        "mcp__demo_mcp__trusted",
        "mcp__demo_mcp__unknown",
        "mcp__demo_mcp__preset_read",
    ]
    assert by_name["mcp__demo_mcp__echo"].risk is ToolRisk.READ
    assert by_name["mcp__demo_mcp__write"].risk is ToolRisk.DESTRUCTIVE
    assert by_name["mcp__demo_mcp__trusted"].risk is ToolRisk.WRITE
    assert by_name["mcp__demo_mcp__unknown"].risk is ToolRisk.DESTRUCTIVE
    assert by_name["mcp__demo_mcp__preset_read"].risk is ToolRisk.READ
    echo = by_name["mcp__demo_mcp__echo"]
    assert echo.executor is ExecutorKind.CONNECTOR
    assert echo.connector == {
        "provider": "mcp",
        "connection_id": "conn-1",
        "tool_name": "echo",
        "server_name": "Demo MCP",
    }
    assert echo.timeout_seconds == 7.0
    await gateway.aclose()


async def test_mcp_catalog_failure_keeps_static_tools() -> None:
    service = FakeConnectorService()
    service.mcp_catalog_status = 500
    gateway = make_gateway(service)

    assert [tool.name for tool in await gateway.tools("t-1")] == ["Demo__read_document"]
    await gateway.aclose()


async def test_static_catalog_failure_keeps_mcp_tools() -> None:
    service = FakeConnectorService()
    service.catalog_status = 503
    service.mcp_catalog_status = 200
    service.mcp_catalog_body = {"tools": [mcp_payload()]}
    gateway = make_gateway(service)

    assert [tool.name for tool in await gateway.tools("t-1")] == ["mcp__demo_mcp__echo"]
    await gateway.aclose()
