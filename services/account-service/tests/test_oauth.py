"""OAuth:授权 URL、state 签名、code 交换与首次登录建账号。"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from account_service.core.config import Settings
from account_service.main import create_app
from fastapi.testclient import TestClient


def _handler(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith(("/token", "/access_token")):
        return httpx.Response(200, json={"access_token": "provider-token"})
    if request.url.path.endswith("/userinfo"):
        return httpx.Response(
            200,
            json={
                "sub": "google-sub-1",
                "email": "oauth-user@example.com",
                "name": "OAuth User",
            },
        )
    if request.url.path == "/user":
        return httpx.Response(
            200, json={"id": 42, "login": "octocat", "name": "Octo", "email": None}
        )
    if request.url.path == "/user/emails":
        return httpx.Response(
            200,
            json=[{"email": "octo@example.com", "primary": True, "verified": True}],
        )
    return httpx.Response(404, json={"code": "not_found"})


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        env="dev",
        database_url=f"sqlite+aiosqlite:///{tmp_path}/oauth.db",
        auto_create_tables=True,
        internal_secret="internal-secret",
        oauth_state_secret="oauth-state-secret",
        google_client_id="google-client",
        google_client_secret="google-secret",
        github_client_id="github-client",
        github_client_secret="github-secret",
    )


@pytest.fixture()
def oauth_client(tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(_settings(tmp_path), oauth_transport=httpx.MockTransport(_handler))
    with TestClient(app) as client:
        yield client


def test_google_authorize_and_exchange(oauth_client: TestClient) -> None:
    authorize = oauth_client.get(
        "/v1/auth/oauth/google/authorize",
        params={"redirect_uri": "http://localhost:5173/api/auth/oauth/google/callback"},
    )
    assert authorize.status_code == 200
    body = authorize.json()
    assert body["authorization_url"].startswith(
        "https://accounts.google.com/o/oauth2/v2/auth?"
    )
    assert "code_challenge=" in body["authorization_url"]

    exchanged = oauth_client.post(
        "/v1/auth/oauth/google/exchange",
        json={"code": "provider-code", "state": body["state"]},
    )
    assert exchanged.status_code == 200
    token = exchanged.json()
    assert token["subject"] == "oauth-user@example.com"
    assert len(token["account_id"]) == 32
    assert token["access_token"]
    assert token["refresh_token"]
    # 响应扁平,不再有组织/角色嵌套
    assert set(token) == {
        "access_token",
        "refresh_token",
        "token_type",
        "expires_in",
        "account_id",
        "subject",
        "session_id",
    }

    # 同一身份再次登录复用账号(不重复建账号)
    second = oauth_client.post(
        "/v1/auth/oauth/google/exchange",
        json={"code": "provider-code", "state": body["state"]},
    )
    assert second.status_code == 200
    assert second.json()["account_id"] == token["account_id"]


def _github_state(client: TestClient) -> str:
    authorize = client.get(
        "/v1/auth/oauth/github/authorize",
        params={"redirect_uri": "http://localhost:5173/api/auth/oauth/github/callback"},
    )
    assert authorize.status_code == 200
    return authorize.json()["state"]


def test_github_exchange_uses_primary_email(oauth_client: TestClient) -> None:
    state = _github_state(oauth_client)

    exchanged = oauth_client.post(
        "/v1/auth/oauth/github/exchange",
        json={"code": "provider-code", "state": state},
    )
    assert exchanged.status_code == 200
    assert exchanged.json()["subject"] == "octo@example.com"


def test_github_exchange_falls_back_to_noreply_email(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/access_token"):
            return httpx.Response(200, json={"access_token": "provider-token"})
        if request.url.path == "/user":
            return httpx.Response(200, json={"id": 42, "login": "octocat"})
        if request.url.path == "/user/emails":
            # 只有非 primary 的已验证邮箱:不能当账号邮箱用
            return httpx.Response(
                200,
                json=[
                    {"email": "octo@example.com", "primary": False, "verified": True}
                ],
            )
        return httpx.Response(404, json={"code": "not_found"})

    app = create_app(_settings(tmp_path), oauth_transport=httpx.MockTransport(handler))
    with TestClient(app) as client:
        exchanged = client.post(
            "/v1/auth/oauth/github/exchange",
            json={"code": "provider-code", "state": _github_state(client)},
        )
    assert exchanged.status_code == 200
    assert exchanged.json()["subject"] == "github-42@users.noreply.github.com"


def test_github_token_error_body_is_upstream_error(tmp_path: Path) -> None:
    """GitHub 无效 code 返回 200 + error 体,必须当作失败而不是 KeyError。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/access_token"):
            return httpx.Response(
                200,
                json={
                    "error": "bad_verification_code",
                    "error_description": "The code passed is incorrect or expired.",
                },
            )
        return httpx.Response(404, json={"code": "not_found"})

    app = create_app(_settings(tmp_path), oauth_transport=httpx.MockTransport(handler))
    with TestClient(app) as client:
        response = client.post(
            "/v1/auth/oauth/github/exchange",
            json={"code": "bad-code", "state": _github_state(client)},
        )
    assert response.status_code == 502
    assert response.json()["code"] == "oauth.provider_error"


def test_oauth_provider_disabled(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        env="dev",
        database_url=f"sqlite+aiosqlite:///{tmp_path}/no-oauth.db",
        auto_create_tables=True,
    )
    app = create_app(settings, oauth_transport=httpx.MockTransport(_handler))
    with TestClient(app) as client:
        response = client.get(
            "/v1/auth/oauth/google/authorize",
            params={"redirect_uri": "http://localhost:5173/callback"},
        )
    assert response.status_code == 400
    assert response.json()["code"] == "oauth.provider_disabled"
