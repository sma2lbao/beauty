"""API Key(M3-01):只显示一次明文、哈希存储、轮换/吊销、内部校验(账号隔离)。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from account_service.main import create_app
from fastapi.testclient import TestClient

from tests.conftest import (
    _IDP,
    ACCOUNT,
    OTHER_ACCOUNT,
    _register_account,
    _settings,
    self_verified_client,
)


def _client(tmp_path: Path) -> TestClient:
    app = create_app(
        _settings(tmp_path, internal_secret="internal-secret"),
        token_verifier=_IDP.verifier(),
    )
    return TestClient(app)


def _create(client: TestClient, account: dict | None = None) -> dict:
    response = client.post(
        "/v1/api-keys",
        json={"name": "mcp", "scopes": ["mcp:tools:read", "mcp:tools:call"]},
        headers=account or ACCOUNT,
    )
    assert response.status_code == 201
    return response.json()


def test_create_returns_plaintext_once_and_hashes_db(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        created = _create(client)
        plaintext = created["key"]
        assert plaintext.startswith("bm_live_")
        assert created["masked_key"].endswith(created["key_hint"])
        assert "masked_key" in created

        listing = client.get("/v1/api-keys", headers=ACCOUNT).json()
        assert listing[0]["id"] == created["id"]
        assert "key" not in listing[0]
        assert plaintext not in str(listing)

        conn = sqlite3.connect(tmp_path / "test.db")
        stored = conn.execute("select key_hash, key_hint from api_keys").fetchone()
        conn.close()
        assert plaintext not in stored[0]
        assert len(stored[0]) == 64
        assert stored[1] == created["key_hint"]


def test_verify_rotate_and_revoke(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        created = _create(client)
        key = created["key"]

        verified = client.post(
            "/v1/api-keys/verify",
            json={"key": key},
            headers={"X-Internal-Secret": "internal-secret"},
        )
        assert verified.status_code == 200
        assert verified.json()["account_id"]
        assert "mcp:tools:call" in verified.json()["scopes"]
        # 该用例只有 token、没有 users 行:有效角色按最小权限回落 user
        assert verified.json()["role"] == "user"

        rotated = client.post(f"/v1/api-keys/{created['id']}/rotate", headers=ACCOUNT)
        assert rotated.status_code == 200
        new_key = rotated.json()["key"]
        assert new_key != key

        # 旧 key 已吊销
        old = client.post(
            "/v1/api-keys/verify",
            json={"key": key},
            headers={"X-Internal-Secret": "internal-secret"},
        )
        assert old.status_code == 401
        assert (
            client.post(
                "/v1/api-keys/verify",
                json={"key": new_key},
                headers={"X-Internal-Secret": "internal-secret"},
            ).status_code
            == 200
        )

        assert (
            client.delete(
                f"/v1/api-keys/{rotated.json()['id']}", headers=ACCOUNT
            ).status_code
            == 204
        )
        assert (
            client.post(
                "/v1/api-keys/verify",
                json={"key": new_key},
                headers={"X-Internal-Secret": "internal-secret"},
            ).status_code
            == 401
        )


def test_verify_reports_effective_admin_role(tmp_path: Path) -> None:
    """API Key 校验返回有效角色:ADMIN_EMAILS 或 users.role=admin → admin。"""
    with self_verified_client(
        tmp_path,
        internal_secret="internal-secret",
        admin_emails=["admin@example.com"],
    ) as client:
        account = _register_account(client, email="admin@example.com")
        created = client.post(
            "/v1/api-keys",
            json={"name": "mcp", "scopes": ["mcp:tools:call"]},
            headers={"Authorization": f"Bearer {account['access_token']}"},
        )
        assert created.status_code == 201

        verified = client.post(
            "/v1/api-keys/verify",
            json={"key": created.json()["key"]},
            headers={"X-Internal-Secret": "internal-secret"},
        )
        assert verified.status_code == 200
        assert verified.json()["role"] == "admin"


def test_internal_verify_requires_secret_and_account_isolation(
    tmp_path: Path,
) -> None:
    with _client(tmp_path) as client:
        created = _create(client)
        wrong = client.post("/v1/api-keys/verify", json={"key": created["key"]})
        assert wrong.status_code == 401
        assert client.get("/v1/api-keys", headers=OTHER_ACCOUNT).json() == []
