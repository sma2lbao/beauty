"""MCP 预设、内部连接目录与 401 刷新重试测试。"""

from __future__ import annotations

import httpx2
import pytest
from connector_service.mcp.client import MCPAuthRequired
from connector_service.models.mcp import MCPConnection
from connector_service.services import mcp_connections as connections_service
from connector_service.services import mcp_execution
from fastapi.testclient import TestClient

from tests.conftest import ACCOUNT, INTERNAL_HEADERS
from tests.test_mcp_runtime import modern_handler


def _use_mcp_transport(client: TestClient) -> None:
    client.app.state.mcp_http_transport = httpx2.MockTransport(modern_handler)


def test_mcp_presets_list_and_ensure_idempotent(client: TestClient) -> None:
    listed = client.get("/v1/mcp/presets", headers=ACCOUNT)
    assert listed.status_code == 200
    presets = listed.json()["presets"]
    assert [item["key"] for item in presets] == ["notion"]
    assert presets[0]["url"] == "https://mcp.notion.com/mcp"
    assert "read_prefixes" not in presets[0]

    first = client.post("/v1/mcp/presets/notion", headers=ACCOUNT)
    assert first.status_code == 200
    created = first.json()
    assert created["name"] == "Notion"
    assert created["transport"] == "http"
    assert created["url"] == "https://mcp.notion.com/mcp"
    assert created["auto_approve"] is False
    assert created["tools_allowlist"] == []

    second = client.post("/v1/mcp/presets/notion", headers=ACCOUNT)
    assert second.status_code == 200
    assert second.json()["id"] == created["id"]
    assert len(client.get("/v1/mcp/servers", headers=ACCOUNT).json()) == 1

    unknown = client.post("/v1/mcp/presets/slack", headers=ACCOUNT)
    assert unknown.status_code == 404
    assert unknown.json()["code"] == "mcp.preset_not_found"


def test_internal_connections_exposes_metadata_without_secrets(
    client: TestClient,
) -> None:
    created = client.post(
        "/v1/mcp/servers",
        headers=ACCOUNT,
        json={
            "name": "meta-mcp",
            "url": "https://mcp.example/mcp",
            "token": "super-secret-token",
            "auto_approve": True,
            "tools_allowlist": ["echo"],
            "timeout_seconds": 7,
        },
    ).json()
    response = client.get("/v1/internal/mcp/connections", headers=INTERNAL_HEADERS)
    assert response.status_code == 200
    connections = response.json()["connections"]
    assert len(connections) == 1
    item = connections[0]
    assert item["id"] == created["id"]
    assert item["auto_approve"] is True
    assert item["tools_allowlist"] == ["echo"]
    assert item["timeout_seconds"] == 7
    assert item["has_token"] is True
    assert "super-secret-token" not in response.text
    assert "encrypted_token" not in item

    unauth = client.get("/v1/internal/mcp/connections", headers=ACCOUNT)
    assert unauth.status_code == 401


async def test_internal_execute_includes_connection_id(
    client: TestClient,
) -> None:
    _use_mcp_transport(client)
    created = client.post(
        "/v1/mcp/servers",
        headers=ACCOUNT,
        json={"name": "id-mcp", "url": "https://mcp.example/mcp"},
    ).json()
    connection_id = created["id"]
    tested = client.post(
        f"/v1/mcp/servers/{connection_id}/test",
        headers=ACCOUNT,
    )
    assert tested.status_code == 200
    executed = client.post(
        f"/v1/internal/mcp/connections/{connection_id}/execute",
        headers=INTERNAL_HEADERS,
        json={"tool": "echo", "arguments": {"text": "hi"}},
    )
    assert executed.status_code == 200
    assert executed.json()["connection_id"] == connection_id


async def test_401_refreshes_oauth_token_and_retries_once(
    monkeypatch, client: TestClient
) -> None:
    connection = MCPConnection(
        id="c-1",
        account_id="a-1",
        name="oauth-mcp",
        url="https://mcp.example/mcp",
        enabled=True,
        encrypted_token=None,
        tools_allowlist=[],
        tools_cache=[],
        timeout_seconds=5,
    )
    tokens: list[str | None] = ["old", "new"]
    seen: list[str | None] = []

    async def fake_resolve(session, conn, settings, *, force=False, transport=None):
        return tokens.pop(0) if tokens else "new"

    async def fake_call(
        target, *, tool_name, arguments, http_transport=None, allowed_hosts=()
    ):
        seen.append(target.token)
        if target.token == "old":
            raise MCPAuthRequired()
        return {
            "is_error": False,
            "text": "ok",
            "structured_content": None,
            "content_blocks": [],
        }

    monkeypatch.setattr(mcp_execution, "resolve_token", fake_resolve)
    monkeypatch.setattr(mcp_execution.mcp_client, "call_tool", fake_call)
    result = await mcp_execution._call_tool_with_refresh(
        None,
        connection,
        client.app.state.settings,
        tool_name="echo",
        arguments={},
    )
    assert result["text"] == "ok"
    assert seen == ["old", "new"]
    assert tokens == []


async def test_401_refresh_failure_keeps_auth_required(
    monkeypatch, client: TestClient
) -> None:
    connection = MCPConnection(
        id="c-2",
        account_id="a-1",
        name="oauth-mcp-2",
        url="https://mcp.example/mcp",
        enabled=True,
        encrypted_token=None,
        tools_allowlist=[],
        tools_cache=[],
        timeout_seconds=5,
    )

    async def fake_resolve(session, conn, settings, *, force=False, transport=None):
        if force:
            return None
        return "old"

    async def fake_call(*args, **kwargs):
        raise MCPAuthRequired()

    monkeypatch.setattr(mcp_execution, "resolve_token", fake_resolve)
    monkeypatch.setattr(mcp_execution.mcp_client, "call_tool", fake_call)
    with pytest.raises(MCPAuthRequired):
        await mcp_execution._call_tool_with_refresh(
            None,
            connection,
            client.app.state.settings,
            tool_name="echo",
            arguments={},
        )


def test_tool_descriptors_include_approval_and_timeout_metadata() -> None:
    connection = MCPConnection(
        id="c1",
        account_id="t-1",
        name="Demo",
        url="https://mcp.example/mcp",
        enabled=True,
        auto_approve=True,
        timeout_seconds=9,
        tools_allowlist=[],
        tools_cache=[{"name": "echo", "description": "ok"}],
    )
    descriptors = connections_service.tool_descriptors([connection])
    assert descriptors[0]["auto_approve"] is True
    assert descriptors[0]["timeout_seconds"] == 9.0

    preset_connection = MCPConnection(
        id="c2",
        account_id="t-1",
        name="Notion",
        url="https://mcp.notion.com/mcp",
        enabled=True,
        auto_approve=False,
        tools_allowlist=[],
        tools_cache=[{"name": "notion-search"}, {"name": "notion-create-pages"}],
    )
    preset_tools = connections_service.tool_descriptors([preset_connection])
    by_tool = {item["tool_name"]: item for item in preset_tools}
    assert by_tool["notion-search"]["preset_read_only"] is True
    assert by_tool["notion-create-pages"]["preset_read_only"] is False


def test_preset_connection_name_falls_back_when_taken() -> None:
    from connector_service.mcp.presets import preset_for_key
    from connector_service.services.mcp_presets import _preset_connection_name

    preset = preset_for_key("notion")
    assert _preset_connection_name(preset, set()) == "Notion"
    assert _preset_connection_name(preset, {"Notion"}) == "Notion-2"
    assert _preset_connection_name(preset, {"Notion", "Notion-2"}) == "Notion-3"
