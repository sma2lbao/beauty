"""账号级沙箱配额:占用中(creating/running)数量上限与 429 契约。"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from common.service_testkit import app_client
from fastapi.testclient import TestClient
from workspace_service.main import create_app

from tests.conftest import (
    ACCOUNT,
    OTHER,
    FakeSandboxProvider,
    _settings,
    verifier,
)


@pytest.fixture
def quota_client(tmp_path: Path) -> Iterator[TestClient]:
    """单账号上限 1 的应用(其余配置与常规测试一致)。"""
    app = create_app(
        _settings(tmp_path, sandbox_max_per_account=1),
        token_verifier=verifier(),
        sandbox_provider=FakeSandboxProvider(),
    )
    with app_client(app) as client:
        yield client


def _create(client: TestClient, headers: dict[str, str] | None = None) -> Any:
    return client.post("/v1/sandboxes", json={}, headers=headers or ACCOUNT)


def _ensure(
    client: TestClient, scope_key: str, headers: dict[str, str] | None = None
) -> Any:
    return client.post(
        "/v1/sandboxes:ensure",
        json={"scope_key": scope_key},
        headers=headers or ACCOUNT,
    )


def test_second_sandbox_is_rejected(quota_client: TestClient) -> None:
    first = _create(quota_client)
    assert first.status_code == 201

    second = _create(quota_client)
    assert second.status_code == 429
    assert second.json()["code"] == "sandbox.quota_exceeded"
    assert second.json()["details"] == {"limit": 1, "active": 1}


def test_destroy_frees_a_slot(quota_client: TestClient) -> None:
    first = _create(quota_client)
    assert first.status_code == 201
    assert _create(quota_client).status_code == 429

    deleted = quota_client.delete(
        f"/v1/sandboxes/{first.json()['id']}", headers=ACCOUNT
    )
    assert deleted.status_code == 204
    assert _create(quota_client).status_code == 201


def test_ensure_reuses_existing_but_blocks_new_scope(
    quota_client: TestClient,
) -> None:
    created = _ensure(quota_client, "conversation:a")
    assert created.status_code == 201
    assert created.json()["created"] is True

    # 同 scope 复用不占新名额
    reused = _ensure(quota_client, "conversation:a")
    assert reused.status_code == 200
    assert reused.json()["created"] is False

    blocked = _ensure(quota_client, "conversation:b")
    assert blocked.status_code == 429
    assert blocked.json()["code"] == "sandbox.quota_exceeded"

    # 配额按账号隔离:另一个账号不受影响
    other = _ensure(quota_client, "conversation:b", headers=OTHER)
    assert other.status_code == 201


def test_zero_disables_quota(tmp_path: Path) -> None:
    app = create_app(
        _settings(tmp_path, sandbox_max_per_account=0),
        token_verifier=verifier(),
        sandbox_provider=FakeSandboxProvider(),
    )
    with app_client(app) as client:
        for _ in range(3):
            assert _create(client).status_code == 201
