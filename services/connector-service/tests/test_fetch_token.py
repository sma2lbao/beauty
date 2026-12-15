"""fetch 凭据签发端点:内部鉴权、账号隔离、状态守卫与主机白名单。"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from tests.conftest import (
    INTERNAL_HEADERS,
    INTERNAL_SECRET,
    insert_connection,
)

TEST_DB = "test.db"


def _issue(
    client: TestClient,
    connection_id: str,
    headers: dict[str, str] = INTERNAL_HEADERS,
):
    return client.post(
        f"/v1/internal/connections/{connection_id}/fetch-token", headers=headers
    )


def test_fetch_token_requires_internal_auth(client: TestClient, tmp_path: Path) -> None:
    conn = insert_connection(tmp_path / TEST_DB, provider="github", account="octo")
    resp = _issue(client, conn["id"], headers={"X-Account-Id": "t-1"})
    assert resp.status_code == 401
    assert resp.json()["code"] == "connector.internal_forbidden"


def test_fetch_token_returns_access_token_and_hosts(
    client: TestClient, tmp_path: Path
) -> None:
    conn = insert_connection(tmp_path / TEST_DB, provider="github", account="octo")
    resp = _issue(client, conn["id"])
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["connection_id"] == conn["id"]
    assert payload["provider"] == "github"
    assert payload["access_token"] == "at-1"
    assert payload["token_type"] == "Bearer"
    assert set(payload["hosts"]) >= {"github.com", "api.github.com"}
    # 内部端点只回短时 access token,不回 refresh token
    assert "refresh_token" not in payload


def test_fetch_token_provider_without_credential_hosts(
    client: TestClient, tmp_path: Path
) -> None:
    conn = insert_connection(tmp_path / TEST_DB, provider="demo", account="u-1")
    resp = _issue(client, conn["id"])
    assert resp.status_code == 200, resp.text
    assert resp.json()["hosts"] == []


def test_fetch_token_account_isolation(client: TestClient, tmp_path: Path) -> None:
    conn = insert_connection(tmp_path / TEST_DB, provider="github", account="octo")
    other_headers = {
        "X-Internal-Secret": INTERNAL_SECRET,
        "X-Account-Id": "t-2",
    }
    resp = _issue(client, conn["id"], headers=other_headers)
    assert resp.status_code == 404


def test_fetch_token_rejects_inactive_or_disabled_connection(
    client: TestClient, tmp_path: Path
) -> None:
    revoked = insert_connection(
        tmp_path / TEST_DB, provider="github", account="octo", status="revoked"
    )
    disabled = insert_connection(
        tmp_path / TEST_DB, provider="github", account="octo2", enabled=False
    )
    for conn in (revoked, disabled):
        resp = _issue(client, conn["id"])
        assert resp.status_code == 409
        assert resp.json()["code"] == "connector.invalid_state"
