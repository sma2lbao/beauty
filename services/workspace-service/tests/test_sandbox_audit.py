"""沙箱审计:创建/执行/销毁落账、失败独立事务、账号隔离与过滤。"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import (
    ACCOUNT,
    OTHER,
    FakeSandboxProvider,
)


def _create(client: TestClient, **payload: Any) -> dict[str, Any]:
    response = client.post("/v1/sandboxes", json=payload or {}, headers=ACCOUNT)
    assert response.status_code == 201, response.text
    return response.json()


def _audit(client: TestClient, headers: dict[str, str] | None = None, **params: Any):
    response = client.get(
        "/v1/sandbox-audit", params=params, headers=headers or ACCOUNT
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_create_exec_destroy_are_audited(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    sandbox = _create(client, kind="skill")

    exec_response = client.post(
        f"/v1/sandboxes/{sandbox['id']}/exec",
        json={"argv": ["echo", "hi"], "env": {"TOKEN": "secret-value", "A": "1"}},
        headers=ACCOUNT,
    )
    assert exec_response.status_code == 200

    deleted = client.delete(f"/v1/sandboxes/{sandbox['id']}", headers=ACCOUNT)
    assert deleted.status_code == 204

    body = _audit(client)
    assert body["total"] == 3
    actions = [item["action"] for item in body["items"]]
    assert actions == ["sandbox.destroy", "sandbox.exec", "sandbox.create"]

    create, exec_event, destroy = reversed(body["items"])
    assert create["status"] == "success"
    assert create["sandbox_id"] == sandbox["id"]
    assert create["detail"]["kind"] == "skill"
    assert create["detail"]["provider"] == "fake"

    assert exec_event["status"] == "success"
    assert exec_event["duration_ms"] == 7
    assert exec_event["detail"]["argv"] == ["echo", "hi"]
    assert exec_event["detail"]["exit_code"] == 0
    # env 只落键名,值不进审计
    assert exec_event["detail"]["env_keys"] == ["A", "TOKEN"]
    assert "secret-value" not in str(body)
    assert "request_id" in exec_event

    assert destroy["status"] == "success"
    assert destroy["sandbox_id"] == sandbox["id"]
    assert destroy["detail"]["external_name"] == sandbox["name"]


def test_failed_create_is_audited_out_of_band(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    sandbox_provider.fail_create = True
    failed = client.post("/v1/sandboxes", json={}, headers=ACCOUNT)
    assert failed.status_code == 502

    body = _audit(client)
    assert body["total"] == 1
    item = body["items"][0]
    assert item["action"] == "sandbox.create"
    assert item["status"] == "failure"
    assert item["sandbox_id"] is not None
    assert item["detail"]["error_code"] == "sandbox.provider_error"


def test_failed_exec_is_audited_out_of_band(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    sandbox = _create(client)
    sandbox_provider.fail_exec = True

    failed = client.post(
        f"/v1/sandboxes/{sandbox['id']}/exec",
        json={"argv": ["false"]},
        headers=ACCOUNT,
    )
    assert failed.status_code == 502

    body = _audit(client, action="sandbox.exec")
    assert body["total"] == 1
    item = body["items"][0]
    assert item["status"] == "failure"
    assert item["sandbox_id"] == sandbox["id"]
    assert item["duration_ms"] is not None
    assert item["detail"]["error_code"] == "sandbox.provider_error"
    assert item["detail"]["argv"] == ["false"]


def test_failed_destroy_is_audited_out_of_band(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    sandbox = _create(client)
    sandbox_provider.fail_destroy = True

    failed = client.delete(f"/v1/sandboxes/{sandbox['id']}", headers=ACCOUNT)
    assert failed.status_code == 502

    body = _audit(client, action="sandbox.destroy")
    assert body["total"] == 1
    assert body["items"][0]["status"] == "failure"
    assert body["items"][0]["detail"]["error_code"] == "sandbox.provider_error"


def test_ensure_audits_only_new_sandboxes(client: TestClient) -> None:
    first = client.post(
        "/v1/sandboxes:ensure",
        json={"scope_key": "conversation:a"},
        headers=ACCOUNT,
    )
    assert first.status_code == 201

    reused = client.post(
        "/v1/sandboxes:ensure",
        json={"scope_key": "conversation:a"},
        headers=ACCOUNT,
    )
    assert reused.status_code == 200
    assert _audit(client)["total"] == 1

    second = client.post(
        "/v1/sandboxes:ensure",
        json={"scope_key": "conversation:b"},
        headers=ACCOUNT,
    )
    assert second.status_code == 201
    assert _audit(client)["total"] == 2


def test_audit_is_account_scoped_and_filterable(client: TestClient) -> None:
    sandbox = _create(client)
    client.post(
        f"/v1/sandboxes/{sandbox['id']}/exec",
        json={"argv": ["true"]},
        headers=ACCOUNT,
    )

    assert _audit(client, headers=OTHER)["total"] == 0

    filtered = _audit(client, sandbox_id=sandbox["id"], action="sandbox.exec")
    assert filtered["total"] == 1
    assert filtered["items"][0]["sandbox_id"] == sandbox["id"]

    assert _audit(client, action="sandbox.destroy")["total"] == 0
