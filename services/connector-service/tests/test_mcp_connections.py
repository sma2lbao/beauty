"""连接器服务的 MCP 连接注册表、工具目录与内部执行端点。"""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlsplit

import httpx2
from connector_service.models.mcp import MCPConnection
from connector_service.services import mcp_connections as connections_service
from fastapi.testclient import TestClient

from tests.conftest import ACCOUNT, INTERNAL_HEADERS
from tests.mcp_oauth_support import REDIRECT_URI, RESOURCE_URL, FakeAuthServer
from tests.test_mcp_runtime import modern_handler


def _use_mcp_transport(client: TestClient) -> None:
    client.app.state.mcp_http_transport = httpx2.MockTransport(modern_handler)


def test_mcp_connection_crud(client: TestClient) -> None:
    created = client.post(
        "/v1/mcp/servers",
        headers=ACCOUNT,
        json={"name": "demo-mcp", "url": "https://mcp.example/mcp"},
    )
    assert created.status_code == 201
    payload = created.json()
    connection_id = payload["id"]
    assert payload["transport"] == "http"
    assert payload["tools"] == []
    assert payload["has_token"] is False

    listed = client.get("/v1/mcp/servers", headers=ACCOUNT).json()
    assert [item["id"] for item in listed] == [connection_id]

    patched = client.patch(
        f"/v1/mcp/servers/{connection_id}",
        headers=ACCOUNT,
        json={"auto_approve": True, "token": "static-token"},
    )
    assert patched.status_code == 200
    assert patched.json()["auto_approve"] is True
    assert patched.json()["has_token"] is True
    assert patched.json()["token_hint"] == "oken"

    duplicate = client.post(
        "/v1/mcp/servers",
        headers=ACCOUNT,
        json={"name": "demo-mcp", "url": "https://mcp.example/other"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "connector.mcp_connection_exists"

    removed = client.delete(f"/v1/mcp/servers/{connection_id}", headers=ACCOUNT)
    assert removed.status_code == 204
    assert client.get("/v1/mcp/servers", headers=ACCOUNT).json() == []


def test_test_connection_caches_tools_and_internal_executes(
    client: TestClient,
) -> None:
    _use_mcp_transport(client)
    created = client.post(
        "/v1/mcp/servers",
        headers=ACCOUNT,
        json={"name": "demo-mcp", "url": "https://mcp.example/mcp"},
    ).json()
    connection_id = created["id"]

    tested = client.post(
        f"/v1/mcp/servers/{connection_id}/test",
        headers=ACCOUNT,
    )
    assert tested.status_code == 200
    assert tested.json()["ok"] is True
    assert tested.json()["tools"][0]["name"] == "echo"

    internal = client.get(
        "/v1/internal/mcp/tools",
        headers=INTERNAL_HEADERS,
    )
    assert internal.status_code == 200
    tools = internal.json()["tools"]
    assert tools[0]["name"] == "mcp__demo_mcp__echo"
    assert tools[0]["annotations"]["readOnlyHint"] is True

    executed = client.post(
        f"/v1/internal/mcp/connections/{connection_id}/execute",
        headers=INTERNAL_HEADERS,
        json={"tool": "echo", "arguments": {"text": "hi"}},
    )
    assert executed.status_code == 200
    payload = executed.json()
    assert payload["ok"] is True
    assert payload["data"]["text"] == "hi"

    disabled = client.patch(
        f"/v1/mcp/servers/{connection_id}",
        headers=ACCOUNT,
        json={"enabled": False},
    )
    assert disabled.status_code == 200
    assert client.get("/v1/internal/mcp/tools", headers=INTERNAL_HEADERS).json() == {
        "tools": []
    }


def test_mcp_auth_required_is_reported(client: TestClient) -> None:
    _use_mcp_transport(client)
    client.app.state.mcp_http_transport = httpx2.MockTransport(
        lambda req: modern_handler(req, auth_status=401)
    )
    created = client.post(
        "/v1/mcp/servers",
        headers=ACCOUNT,
        json={"name": "auth-mcp", "url": "https://mcp.example/mcp"},
    ).json()
    tested = client.post(
        f"/v1/mcp/servers/{created['id']}/test",
        headers=ACCOUNT,
    )
    assert tested.status_code == 200
    payload = tested.json()
    assert payload["ok"] is False
    assert payload["auth_required"] is True
    listed = client.get("/v1/mcp/servers", headers=ACCOUNT).json()[0]
    assert listed["last_status"] == "auth_required"
    assert listed["has_oauth"] is True


def test_internal_mcp_endpoints_require_internal_secret(client: TestClient) -> None:
    missing = client.get("/v1/internal/mcp/tools", headers={"X-Account-Id": "t-1"})
    assert missing.status_code == 401
    assert missing.json()["code"] == "connector.internal_forbidden"

    runtime = client.post(
        "/v1/internal/mcp/runtime/list-tools",
        data={},
        headers={"X-Account-Id": "t-1"},
    )
    assert runtime.status_code in (401, 422)


def test_runtime_endpoints_work_with_mock_transport(client: TestClient) -> None:
    _use_mcp_transport(client)
    listed = client.post(
        "/v1/internal/mcp/runtime/list-tools",
        headers=INTERNAL_HEADERS,
        json={"target": {"url": "https://mcp.example/mcp"}},
    )
    assert listed.status_code == 200
    assert listed.json()["tools"][0]["name"] == "echo"

    called = client.post(
        "/v1/internal/mcp/runtime/call",
        headers=INTERNAL_HEADERS,
        json={
            "target": {"url": "https://mcp.example/mcp"},
            "tool": "echo",
            "arguments": {"text": "hi"},
        },
    )
    assert called.status_code == 200
    assert called.json()["text"] == "hi"


def test_blocked_target_is_rejected_by_api(client: TestClient) -> None:
    created = client.post(
        "/v1/mcp/servers",
        headers=ACCOUNT,
        json={"name": "blocked-mcp", "url": "http://127.0.0.1:8001/mcp"},
    ).json()
    tested = client.post(
        f"/v1/mcp/servers/{created['id']}/test",
        headers=ACCOUNT,
    )
    assert tested.status_code == 200
    assert tested.json()["ok"] is False
    assert "不允许出站" in tested.json()["detail"]


def test_get_update_and_validation_edges(client: TestClient) -> None:
    created = client.post(
        "/v1/mcp/servers",
        headers=ACCOUNT,
        json={"name": "one", "url": "https://mcp.example/one"},
    ).json()
    connection_id = created["id"]
    second = client.post(
        "/v1/mcp/servers",
        headers=ACCOUNT,
        json={"name": "two", "url": "https://mcp.example/two"},
    ).json()

    fetched = client.get(f"/v1/mcp/servers/{connection_id}", headers=ACCOUNT)
    assert fetched.status_code == 200
    assert fetched.json()["name"] == "one"

    conflict = client.patch(
        f"/v1/mcp/servers/{connection_id}",
        headers=ACCOUNT,
        json={"name": "two"},
    )
    assert conflict.status_code == 409

    updated = client.patch(
        f"/v1/mcp/servers/{connection_id}",
        headers=ACCOUNT,
        json={
            "name": "renamed",
            "url": "https://mcp.example/new",
            "tools_allowlist": ["echo"],
            "timeout_seconds": 20,
            "protocol_version": "2026-07-28",
        },
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["name"] == "renamed"
    assert body["url"] == "https://mcp.example/new"
    assert body["tools_allowlist"] == ["echo"]
    assert body["timeout_seconds"] == 20
    assert body["protocol_version"] == "2026-07-28"

    assert (
        client.get(f"/v1/mcp/servers/{second['id']}", headers=ACCOUNT).status_code
        == 200
    )

    invalid_create = client.post(
        "/v1/mcp/servers",
        headers=ACCOUNT,
        json={"name": "bad", "url": "ftp://mcp.example/mcp"},
    )
    assert invalid_create.status_code == 422
    invalid_patch = client.patch(
        f"/v1/mcp/servers/{connection_id}",
        headers=ACCOUNT,
        json={"url": "ftp://mcp.example/mcp"},
    )
    assert invalid_patch.status_code == 422
    invalid_protocol = client.patch(
        f"/v1/mcp/servers/{connection_id}",
        headers=ACCOUNT,
        json={"protocol_version": "bad"},
    )
    assert invalid_protocol.status_code == 422


def test_internal_execute_allowlist_disabled_and_errors(client: TestClient) -> None:
    _use_mcp_transport(client)
    created = client.post(
        "/v1/mcp/servers",
        headers=ACCOUNT,
        json={
            "name": "guarded",
            "url": "https://mcp.example/mcp",
            "tools_allowlist": ["other"],
        },
    ).json()
    connection_id = created["id"]
    denied = client.post(
        f"/v1/internal/mcp/connections/{connection_id}/execute",
        headers=INTERNAL_HEADERS,
        json={"tool": "echo", "arguments": {}},
    )
    assert "允许列表" in denied.text

    client.patch(
        f"/v1/mcp/servers/{connection_id}",
        headers=ACCOUNT,
        json={"tools_allowlist": [], "enabled": False},
    )
    disabled = client.post(
        f"/v1/internal/mcp/connections/{connection_id}/execute",
        headers=INTERNAL_HEADERS,
        json={"tool": "echo", "arguments": {}},
    )
    assert "已停用" in disabled.text

    client.patch(
        f"/v1/mcp/servers/{connection_id}",
        headers=ACCOUNT,
        json={"enabled": True},
    )
    missing = client.post(
        f"/v1/internal/mcp/connections/{connection_id}/execute",
        headers=INTERNAL_HEADERS,
        json={"arguments": {}},
    )
    assert "缺少 tool 参数" in missing.text


def test_oauth_start_callback_and_disconnect(client: TestClient) -> None:
    auth_server = FakeAuthServer()
    client.app.state.http_transport = auth_server.transport
    client.app.state.mcp_http_transport = httpx2.MockTransport(modern_handler)
    client.app.state.settings.mcp_oauth_redirect_uri = REDIRECT_URI
    client.app.state.settings.mcp_allowed_hosts = "mcp.example,resource.local,as.local"
    created = client.post(
        "/v1/mcp/servers",
        headers=ACCOUNT,
        json={"name": "oauth-mcp", "url": RESOURCE_URL},
    ).json()
    connection_id = created["id"]

    started = client.post(
        f"/v1/mcp/servers/{connection_id}/oauth/start",
        headers=ACCOUNT,
        json={"next": "/connectors"},
    )
    assert started.status_code == 200
    authorize_url = started.json()["authorize_url"]
    state = parse_qs(urlsplit(authorize_url).query)["state"][0]

    callback = client.get(
        "/v1/mcp/oauth/callback",
        params={"code": "code-1", "state": state},
        follow_redirects=False,
    )
    assert callback.status_code == 302
    assert callback.headers["location"].startswith("http://web.test/connectors?")
    listed = client.get("/v1/mcp/servers", headers=ACCOUNT).json()[0]
    assert listed["oauth_authorized"] is True
    assert listed["oauth_scopes"] == ["mcp.read"]

    error_callback = client.get(
        "/v1/mcp/oauth/callback",
        params={"error": "access_denied"},
        follow_redirects=False,
    )
    assert error_callback.status_code == 302
    assert "oauth=error" in error_callback.headers["location"]

    disconnected = client.post(
        f"/v1/mcp/servers/{connection_id}/oauth/disconnect",
        headers=ACCOUNT,
    )
    assert disconnected.status_code == 204


def test_internal_execute_error_mapping(client: TestClient) -> None:
    created = client.post(
        "/v1/mcp/servers",
        headers=ACCOUNT,
        json={"name": "errors", "url": "https://mcp.example/mcp"},
    ).json()
    connection_id = created["id"]

    def only_call_fails(request: httpx2.Request) -> httpx2.Response:
        if request.method == "POST":
            body = json.loads(request.content or b"{}")
            if body.get("method") == "tools/call":
                return httpx2.Response(
                    401,
                    headers={"WWW-Authenticate": "Bearer"},
                    json={"error": "unauthorized"},
                )
        return modern_handler(request)

    client.app.state.mcp_http_transport = httpx2.MockTransport(only_call_fails)
    auth_required = client.post(
        f"/v1/internal/mcp/connections/{connection_id}/execute",
        headers=INTERNAL_HEADERS,
        json={"tool": "echo", "arguments": {}},
    )
    assert auth_required.status_code == 200
    assert auth_required.json()["ok"] is False
    assert auth_required.json()["error"]["code"] == "connector.mcp_auth_required"

    def call_500(request: httpx2.Request) -> httpx2.Response:
        if request.method == "POST":
            body = json.loads(request.content or b"{}")
            if body.get("method") == "tools/call":
                return httpx2.Response(500, json={"error": "boom"})
        return modern_handler(request)

    client.app.state.mcp_http_transport = httpx2.MockTransport(call_500)
    failed = client.post(
        f"/v1/internal/mcp/connections/{connection_id}/execute",
        headers=INTERNAL_HEADERS,
        json={"tool": "echo", "arguments": {}},
    )
    assert failed.status_code == 200
    assert failed.json()["ok"] is False
    assert failed.json()["error"]["retryable"] is True


def test_tool_descriptor_filters_bad_and_disallowed_entries() -> None:
    connection = MCPConnection(
        id="c1",
        account_id="t-1",
        name="Demo MCP",
        url="https://mcp.example/mcp",
        enabled=True,
        tools_allowlist=["keep"],
        tools_cache=[
            "not-a-dict",
            {"name": ""},
            {"name": "drop"},
            {"name": "keep", "description": "ok"},
        ],
    )
    descriptors = connections_service.tool_descriptors([connection])
    assert [item["name"] for item in descriptors] == ["mcp__demo_mcp__keep"]
