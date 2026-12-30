from __future__ import annotations

import httpx
from api_gateway.main import create_app
from fastapi.testclient import TestClient

from tests.conftest import handler as upstream_handler
from tests.conftest import login, settings

TRACEPARENT = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"


def test_login_sets_httponly_cookie_and_hides_tokens(client: TestClient) -> None:
    response = client.post(
        "/api/auth/login",
        json={"email": "user@example.com", "password": "password123"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["authenticated"] is True
    assert body["user"]["email"] == "user@example.com"
    assert "access_token" not in body
    set_cookie = response.headers["set-cookie"].lower()
    assert "httponly" in set_cookie
    assert "bm_session=" in set_cookie

    session = client.get("/api/auth/session")
    assert session.status_code == 200
    assert session.json()["user"]["account_id"] == "a1"


def test_refresh_and_logout_require_csrf(client: TestClient) -> None:
    csrf = login(client)

    assert client.post("/api/auth/refresh").status_code == 403
    refreshed = client.post("/api/auth/refresh", headers={"X-CSRF-Token": csrf})
    assert refreshed.status_code == 200
    assert refreshed.json()["user"]["account_id"] == "a1"

    # refresh 会轮换 CSRF cookie,后续请求要用新的
    rotated = client.cookies.get("bm_csrf")
    assert rotated
    assert client.post("/api/auth/logout").status_code == 403
    assert (
        client.post("/api/auth/logout", headers={"X-CSRF-Token": rotated}).status_code
        == 204
    )
    assert client.get("/api/auth/session").status_code == 401


def test_proxy_injects_bearer_and_passes_response(client: TestClient) -> None:
    login(client)
    response = client.get("/api/v1/runs")
    assert response.status_code == 200
    assert response.json()[0]["id"] == "r1"


def test_proxy_refreshes_once_on_401(client: TestClient) -> None:
    login(client)
    response = client.get("/api/v1/runs/expired")
    assert response.status_code == 200
    assert response.json()["id"] == "r1"
    # refresh 后 Cookie 已轮换,后续 session 仍有效
    assert client.get("/api/auth/session").status_code == 200


def test_file_download_streams_bytes(client: TestClient) -> None:
    login(client)
    response = client.get("/api/files/a1")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/markdown")
    assert "attachment" in response.headers["content-disposition"]
    assert response.text == "# 周报"


def test_proxy_passes_preview_security_headers(client: TestClient) -> None:
    login(client)
    response = client.get("/api/workspace/v1/artifacts/p1/preview")
    assert response.status_code == 200
    assert response.headers["content-disposition"] == "inline"
    assert response.headers["content-security-policy"].startswith("sandbox;")
    assert response.headers["x-content-type-options"] == "nosniff"


def test_stream_token_requires_session(client: TestClient) -> None:
    csrf = login(client)
    response = client.post(
        "/api/stream-token",
        json={"run_id": "r1"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    assert response.json()["token"] == "stream-token"
    assert response.json()["url"].endswith("/api/v1/runs/r1/events/stream")


def test_oauth_start_redirects_to_provider(client: TestClient) -> None:
    response = client.get("/api/auth/oauth/google/start", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"].startswith(
        "https://accounts.google.com/o/oauth2/v2/auth"
    )


def test_oauth_github_start_redirects_to_github(client: TestClient) -> None:
    response = client.get("/api/auth/oauth/github/start", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"].startswith(
        "https://github.com/login/oauth/authorize"
    )


def test_oauth_github_callback_sets_session(client: TestClient) -> None:
    response = client.get(
        "/api/auth/oauth/github/callback",
        params={"code": "code-1", "state": "signed-state"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["location"].endswith("/")
    assert client.get("/api/auth/session").status_code == 200


def test_oauth_start_failure_returns_to_login() -> None:
    """provider 未配置或上游报错时,浏览器必须回登录页而不是停在 4xx JSON。"""

    def failing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "code": "oauth.provider_disabled",
                "message": "github 登录未配置",
            },
        )

    app = create_app(settings(), transport=httpx.MockTransport(failing))
    with TestClient(app) as client:
        response = client.get("/api/auth/oauth/github/start", follow_redirects=False)
    assert response.status_code == 302
    location = response.headers["location"]
    assert "/login?" in location
    assert "oauth_error=oauth.provider_disabled" in location


def test_oauth_callback_sets_session(client: TestClient) -> None:
    response = client.get(
        "/api/auth/oauth/google/callback",
        params={"code": "code-1", "state": "signed-state"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["location"].endswith("/")
    assert client.get("/api/auth/session").status_code == 200


def test_proxy_streams_sse(client: TestClient) -> None:
    login(client)
    response = client.get("/api/v1/runs/r1/events/stream")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "stream.end" in response.text


def test_proxy_streams_sse_by_path_without_accept(client: TestClient) -> None:
    """客户端没声明 Accept 也要流式转发:否则长连接被缓冲到读超时 → 500。"""
    login(client)
    response = client.get("/api/v1/notifications/stream")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "ready" in response.text


def test_proxy_stream_uses_no_read_timeout() -> None:
    """SSE 流关闭读超时:否则静默超过网关默认 30s 的流会被网关中途切断。"""
    seen: dict[str, dict[str, float | None]] = {}

    def recording(request: httpx.Request) -> httpx.Response:
        key = "stream" if request.url.path.endswith("/stream") else "plain"
        seen[key] = dict(request.extensions["timeout"])
        return upstream_handler(request)

    app = create_app(settings(), transport=httpx.MockTransport(recording))
    with TestClient(app) as client:
        login(client)
        assert client.get("/api/v1/notifications/stream").status_code == 200
        assert client.get("/api/v1/runs").status_code == 200

    assert seen["stream"]["read"] is None
    assert seen["plain"]["read"] == 30.0


def test_proxy_forwards_request_id_and_traceparent() -> None:
    """观测链路:入站 request_id/traceparent 透传给下游,并在响应头回写。"""
    seen: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return upstream_handler(request)

    app = create_app(settings(), transport=httpx.MockTransport(recording))
    with TestClient(app) as client:
        login(client)
        response = client.get(
            "/api/v1/runs",
            headers={"X-Request-ID": "req-abc-123", "traceparent": TRACEPARENT},
        )

    assert response.status_code == 200
    assert response.headers["x-request-id"] == "req-abc-123"
    proxied = next(item for item in seen if item.url.path.endswith("/v1/runs"))
    assert proxied.headers["x-request-id"] == "req-abc-123"
    # 开追踪时 httpx 插桩用当前 client span 的 traceparent 覆盖代理头:
    # trace-id 沿用入站(同一条链路),span-id 换成下游调用的 client span。
    version, trace_id, span_id, flags = proxied.headers["traceparent"].split("-")
    assert version == "00"
    assert trace_id == TRACEPARENT.split("-")[1]
    assert len(span_id) == 16
    assert flags == "01"
