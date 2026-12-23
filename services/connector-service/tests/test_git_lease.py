"""内部 Git 租约:仓库权限校验、ref 解析与短时凭据返回。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from common.service_testkit import app_client
from connector_service.core.config import Settings
from connector_service.main import create_app
from connector_service.providers.github import GithubProvider
from connector_service.repositories import ConnectionRepository
from fastapi.testclient import TestClient

from tests.conftest import (
    _IDP,
    INTERNAL_HEADERS,
    _settings,
    insert_connection,
)
from tests.github_mock import GithubMock

TENANT = "t-1"


def _app(tmp_path: Path, mock: GithubMock) -> TestClient:
    settings: Settings = _settings(
        tmp_path,
        providers_enabled="github",
        github_client_id="cid",
        github_client_secret="secret",
    )
    return create_app(
        settings,
        token_verifier=_IDP.verifier(),
        http_transport=httpx.MockTransport(mock.handler),
    )


def _credentials(
    access_token: str = "ghu_test", expired: bool = False
) -> dict[str, object]:
    now = datetime.now(UTC)
    return {
        "access_token": access_token,
        "refresh_token": "ghr_test",
        "token_type": "Bearer",
        "scope": "",
        "expires_at": (
            now - timedelta(minutes=5) if expired else now + timedelta(hours=8)
        ).isoformat(),
        "refresh_expires_at": (now + timedelta(days=180)).isoformat(),
    }


def test_internal_git_lease_resolves_branch(tmp_path: Path) -> None:
    mock = GithubMock()
    app = _app(tmp_path, mock)
    db = tmp_path / "test.db"
    with app_client(app) as client:
        insert_connection(
            db,
            provider="github",
            account="octocat",
            credentials=_credentials(),
        )
        response = client.post(
            "/v1/internal/git/lease",
            headers=INTERNAL_HEADERS,
            json={"provider": "github", "repository": "octo/hello", "ref": "main"},
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["provider"] == "github"
    assert body["repository"] == "octo/hello"
    assert body["remote_url"] == "https://github.com/octo/hello.git"
    assert body["password"] == "ghu_test"
    assert body["resolved_commit"] == "a" * 40
    assert body["branch"] == "main"
    assert body["base_commit"] == "a" * 40
    assert "+refs/heads/main:refs/remotes/origin/main" in body["fetch_refs"]
    assert "github.com" in body["hosts"]
    assert body["expires_at"] is not None


def test_internal_git_lease_resolves_pr(tmp_path: Path) -> None:
    mock = GithubMock()
    app = _app(tmp_path, mock)
    db = tmp_path / "test.db"
    with app_client(app) as client:
        insert_connection(
            db,
            provider="github",
            account="octocat",
            credentials=_credentials(),
        )
        response = client.post(
            "/v1/internal/git/lease",
            headers=INTERNAL_HEADERS,
            json={"provider": "github", "repository": "octo/hello", "ref": "pull:3"},
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["resolved_commit"] == "abc123"
    assert body["branch"] == "pull/3"
    assert body["base_commit"] == "b" * 40
    assert body["fetch_refs"] == ["+refs/pull/3/head:refs/remotes/origin/pr/3"]


def test_internal_git_lease_requires_connection(tmp_path: Path) -> None:
    mock = GithubMock()
    app = _app(tmp_path, mock)
    with app_client(app) as client:
        response = client.post(
            "/v1/internal/git/lease",
            headers=INTERNAL_HEADERS,
            json={"provider": "github", "repository": "octo/hello"},
        )
    assert response.status_code == 404
    assert response.json()["code"] == "connector.connection_missing"


def test_internal_git_lease_unsupported_provider(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path,
        providers_enabled="demo,github",
        github_client_id="cid",
        github_client_secret="secret",
    )
    app = create_app(
        settings,
        token_verifier=_IDP.verifier(),
        http_transport=httpx.MockTransport(GithubMock().handler),
    )
    db = tmp_path / "test.db"
    with app_client(app) as client:
        insert_connection(db, provider="demo", account="u-1")
        response = client.post(
            "/v1/internal/git/lease",
            headers=INTERNAL_HEADERS,
            json={"provider": "demo", "repository": "octo/hello"},
        )
    assert response.status_code == 400, response.text
    assert response.json()["code"] == "connector.git_unsupported"


def test_internal_git_lease_refresh_failure(tmp_path: Path) -> None:
    mock = GithubMock()
    app = _app(tmp_path, mock)
    db = tmp_path / "test.db"
    credentials = _credentials(expired=True)
    credentials["refresh_token"] = "bad-refresh"
    with app_client(app) as client:
        insert_connection(
            db,
            provider="github",
            account="octocat",
            credentials=credentials,
            expires_at=datetime.now(UTC) - timedelta(minutes=5),
        )
        response = client.post(
            "/v1/internal/git/lease",
            headers=INTERNAL_HEADERS,
            json={"provider": "github", "repository": "octo/hello"},
        )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "connector.auth_expired"


def test_internal_git_lease_repository_not_found(tmp_path: Path) -> None:
    mock = GithubMock()
    mock.fail["/repos/octo/hello"] = httpx.Response(404, json={"message": "Not Found"})
    app = _app(tmp_path, mock)
    db = tmp_path / "test.db"
    with app_client(app) as client:
        insert_connection(
            db,
            provider="github",
            account="octocat",
            credentials=_credentials(),
        )
        response = client.post(
            "/v1/internal/git/lease",
            headers=INTERNAL_HEADERS,
            json={"provider": "github", "repository": "octo/hello"},
        )
    assert response.status_code == 502, response.text
    assert response.json()["code"] == "connector.repository_not_found"


def test_internal_git_lease_rejects_inactive_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _inactive(self, account_id: str, provider: str):
        del self, account_id, provider
        return SimpleNamespace(enabled=False, status="expired", id="c1")

    monkeypatch.setattr(ConnectionRepository, "latest_active", _inactive)
    app = _app(tmp_path, GithubMock())
    with app_client(app) as client:
        response = client.post(
            "/v1/internal/git/lease",
            headers=INTERNAL_HEADERS,
            json={"provider": "github", "repository": "octo/hello"},
        )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "connector.invalid_state"


def test_internal_git_lease_maps_http_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _boom(self, *args, **kwargs):
        del self, args, kwargs
        raise httpx.ConnectError("down")

    monkeypatch.setattr(GithubProvider, "resolve_git_ref", _boom)
    app = _app(tmp_path, GithubMock())
    db = tmp_path / "test.db"
    with app_client(app) as client:
        insert_connection(
            db,
            provider="github",
            account="octocat",
            credentials=_credentials(),
        )
        response = client.post(
            "/v1/internal/git/lease",
            headers=INTERNAL_HEADERS,
            json={"provider": "github", "repository": "octo/hello"},
        )
    assert response.status_code == 502, response.text
    assert response.json()["code"] == "connector.upstream_unavailable"


def test_internal_git_lease_without_credential_expiry(tmp_path: Path) -> None:
    mock = GithubMock()
    app = _app(tmp_path, mock)
    db = tmp_path / "test.db"
    credentials = _credentials()
    credentials["expires_at"] = None
    with app_client(app) as client:
        insert_connection(
            db,
            provider="github",
            account="octocat",
            credentials=credentials,
        )
        response = client.post(
            "/v1/internal/git/lease",
            headers=INTERNAL_HEADERS,
            json={"provider": "github", "repository": "octo/hello"},
        )
    assert response.status_code == 200, response.text
    assert response.json()["expires_at"] is not None


def test_internal_git_lease_accepts_commit_sha(tmp_path: Path) -> None:
    mock = GithubMock()
    app = _app(tmp_path, mock)
    db = tmp_path / "test.db"
    sha = "a" * 40
    with app_client(app) as client:
        insert_connection(
            db,
            provider="github",
            account="octocat",
            credentials=_credentials(),
        )
        response = client.post(
            "/v1/internal/git/lease",
            headers=INTERNAL_HEADERS,
            json={"provider": "github", "repository": "octo/hello", "ref": sha},
        )
    assert response.status_code == 200, response.text
    assert response.json()["resolved_commit"] == sha
