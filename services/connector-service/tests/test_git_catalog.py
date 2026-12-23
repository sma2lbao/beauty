"""Git 仓库/分支目录端点:选择器枚举、账号隔离与错误映射。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from common.service_testkit import app_client
from connector_service.core.config import Settings
from connector_service.main import create_app
from fastapi.testclient import TestClient

from tests.conftest import _IDP, ACCOUNT, OTHER, _settings, insert_connection
from tests.github_mock import GithubMock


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


def _credentials() -> dict[str, object]:
    now = datetime.now(UTC)
    return {
        "access_token": "ghu_test",
        "refresh_token": "ghr_test",
        "token_type": "Bearer",
        "scope": "",
        "expires_at": (now + timedelta(hours=8)).isoformat(),
        "refresh_expires_at": (now + timedelta(days=180)).isoformat(),
    }


def test_list_repositories_and_branches(tmp_path: Path) -> None:
    mock = GithubMock()
    app = _app(tmp_path, mock)
    db = tmp_path / "test.db"
    with app_client(app) as client:
        insert_connection(
            db, provider="github", account="octocat", credentials=_credentials()
        )
        repos = client.get("/v1/connectors/github/repositories", headers=ACCOUNT)
        branches = client.get(
            "/v1/connectors/github/repositories/octo/hello/branches",
            headers=ACCOUNT,
        )
    assert repos.status_code == 200, repos.text
    body = repos.json()["repositories"]
    assert body == [
        {
            "full_name": "octo/hello",
            "default_branch": "main",
            "private": False,
            "description": "demo repo",
        }
    ]
    assert branches.status_code == 200, branches.text
    assert branches.json()["branches"] == [
        {"name": "main", "commit": "a" * 40},
        {"name": "feature/demo", "commit": "c" * 40},
    ]


def test_repository_query_filters_results(tmp_path: Path) -> None:
    app = _app(tmp_path, GithubMock())
    db = tmp_path / "test.db"
    with app_client(app) as client:
        insert_connection(
            db, provider="github", account="octocat", credentials=_credentials()
        )
        miss = client.get(
            "/v1/connectors/github/repositories?q=nomatch", headers=ACCOUNT
        )
        branch = client.get(
            "/v1/connectors/github/repositories/octo/hello/branches?q=feature",
            headers=ACCOUNT,
        )
    assert miss.status_code == 200
    assert miss.json()["repositories"] == []
    assert [item["name"] for item in branch.json()["branches"]] == ["feature/demo"]


def test_list_repositories_requires_connection_and_account_scope(
    tmp_path: Path,
) -> None:
    app = _app(tmp_path, GithubMock())
    db = tmp_path / "test.db"
    with app_client(app) as client:
        missing = client.get("/v1/connectors/github/repositories", headers=ACCOUNT)
        insert_connection(
            db, provider="github", account="octocat", credentials=_credentials()
        )
        other = client.get("/v1/connectors/github/repositories", headers=OTHER)
    assert missing.status_code == 404
    assert missing.json()["code"] == "connector.connection_missing"
    assert other.status_code == 404
    assert other.json()["code"] == "connector.connection_missing"


def test_list_branches_repository_not_found(tmp_path: Path) -> None:
    mock = GithubMock()
    mock.fail["/repos/octo/missing/branches"] = httpx.Response(
        404, json={"message": "Not Found"}
    )
    app = _app(tmp_path, mock)
    db = tmp_path / "test.db"
    with app_client(app) as client:
        insert_connection(
            db, provider="github", account="octocat", credentials=_credentials()
        )
        response = client.get(
            "/v1/connectors/github/repositories/octo/missing/branches",
            headers=ACCOUNT,
        )
    assert response.status_code == 502, response.text
    assert response.json()["code"] == "connector.repository_not_found"


def test_list_repositories_unsupported_provider(tmp_path: Path) -> None:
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
        response = client.get("/v1/connectors/demo/repositories", headers=ACCOUNT)
    assert response.status_code == 400, response.text
    assert response.json()["code"] == "connector.git_unsupported"
