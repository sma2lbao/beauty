"""沙箱出网策略:schema 校验、规则求值、创建门禁、内部判定与计量。"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from database.session import session_scope
from fastapi.testclient import TestClient
from pydantic import ValidationError
from workspace_service.models.sandbox import SandboxInstance
from workspace_service.schemas.sandbox import SandboxCreate
from workspace_service.services import egress as egress_service
from workspace_service.services.sandbox_provider.protocols import (
    EgressPolicySpec,
    EgressRuleSpec,
)

from .conftest import ACCOUNT, FakeSandboxProvider

ALLOWLIST = {
    "rules": [
        {"host": "api.example.com", "ports": [443]},
        {"host": "*.trusted.test", "ports": [443, 8443]},
        {"host": "blocked.example.com", "ports": [443], "decision": "deny"},
    ]
}


def _payload(**extra):
    return {"network": "allowlist", "egress_policy": ALLOWLIST, **extra}


def _create(client: TestClient, **extra):
    return client.post("/v1/sandboxes", json=_payload(**extra), headers=ACCOUNT)


# ── schema ────────────────────────────────────────────────────────────────


def test_allowlist_requires_policy() -> None:
    with pytest.raises(ValidationError):
        SandboxCreate(network="allowlist")


def test_egress_policy_only_with_allowlist() -> None:
    with pytest.raises(ValidationError):
        SandboxCreate(network="public", egress_policy={"rules": ALLOWLIST["rules"]})


def test_allowlist_requires_allow_rule() -> None:
    with pytest.raises(ValidationError):
        SandboxCreate(
            network="allowlist",
            egress_policy={"rules": [{"host": "a.example.com", "decision": "deny"}]},
        )


@pytest.mark.parametrize(
    "host",
    [
        "*",
        "http://example.com",
        "example.com:443",
        "127.0.0.1",
        "localhost",
        "foo.local",
        "bad_host.example.com",
        "singlelabel",
    ],
)
def test_invalid_host_rejected(host: str) -> None:
    with pytest.raises(ValidationError):
        SandboxCreate(
            network="allowlist",
            egress_policy={"rules": [{"host": host}]},
        )


def test_host_normalized_and_ports_deduped() -> None:
    created = SandboxCreate(
        network="allowlist",
        egress_policy={
            "rules": [{"host": " API.Example.COM. ", "ports": [8443, 443, 443]}]
        },
    )
    rule = created.egress_policy.rules[0]
    assert rule.host == "api.example.com"
    assert rule.ports == [443, 8443]


# ── evaluator ─────────────────────────────────────────────────────────────


def _policy() -> EgressPolicySpec:
    return EgressPolicySpec(
        default="deny",
        rules=(
            EgressRuleSpec("api.example.com", (443,), "allow"),
            EgressRuleSpec("*.trusted.test", (443,), "allow"),
            EgressRuleSpec("blocked.example.com", (443,), "deny"),
        ),
    )


def test_network_deny_blocks_everything() -> None:
    decision = egress_service.evaluate_egress("deny", None, "api.example.com", 443)
    assert not decision.allowed
    assert decision.reason == "egress.network_deny"


def test_public_allows_public_and_blocks_private() -> None:
    assert egress_service.evaluate_egress(
        "public", None, "api.example.com", 443
    ).allowed
    blocked = egress_service.evaluate_egress("public", None, "127.0.0.1", 443)
    assert not blocked.allowed
    assert blocked.reason == "egress.blocked_address"


def test_allowlist_exact_wildcard_and_port() -> None:
    policy = _policy()
    assert egress_service.evaluate_egress(
        "allowlist", policy, "API.example.com", 443
    ).allowed
    assert egress_service.evaluate_egress(
        "allowlist", policy, "a.trusted.test", 443
    ).allowed
    assert egress_service.evaluate_egress(
        "allowlist", policy, "a.b.trusted.test", 443
    ).allowed
    # 通配不匹配 apex;端口也必须命中
    assert not egress_service.evaluate_egress(
        "allowlist", policy, "trusted.test", 443
    ).allowed
    assert not egress_service.evaluate_egress(
        "allowlist", policy, "a.trusted.test", 80
    ).allowed


def test_explicit_deny_wins_over_allow() -> None:
    policy = EgressPolicySpec(
        default="deny",
        rules=(
            EgressRuleSpec("*.example.com", (443,), "allow"),
            EgressRuleSpec("blocked.example.com", (443,), "deny"),
        ),
    )
    decision = egress_service.evaluate_egress(
        "allowlist", policy, "blocked.example.com", 443
    )
    assert not decision.allowed
    assert decision.reason == "egress.policy_deny"


# ── 创建门禁与下发 ─────────────────────────────────────────────────────────


def test_allowlist_rejected_when_provider_unsupported(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    response = _create(client)
    assert response.status_code == 400
    assert response.json()["code"] == "sandbox.egress_unsupported"
    assert sandbox_provider.created == []


def test_allowlist_persisted_and_passed_to_provider(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    sandbox_provider.supports_egress_allowlist = True
    response = _create(client)
    assert response.status_code == 201
    body = response.json()
    assert body["network"] == "allowlist"
    assert body["egress_policy"]["rules"][0]["host"] == "api.example.com"
    spec = sandbox_provider.created[0]
    assert spec.network == "allowlist"
    assert spec.sandbox_id == body["id"]
    assert spec.egress is not None
    assert spec.egress.rules[0].host == "api.example.com"


def test_default_egress_policy_from_settings(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    """请求未给网络/策略时用服务默认值:allowlist + 默认放行域名(仅 443)。"""
    sandbox_provider.supports_egress_allowlist = True
    settings = client.app.state.settings
    settings.sandbox_network = "allowlist"
    settings.sandbox_default_egress_hosts = "github.com,codeload.github.com"
    response = client.post("/v1/sandboxes", json={}, headers=ACCOUNT)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["network"] == "allowlist"
    hosts = [rule["host"] for rule in body["egress_policy"]["rules"]]
    assert hosts == ["github.com", "codeload.github.com"]
    assert all(rule["ports"] == [443] for rule in body["egress_policy"]["rules"])
    spec = sandbox_provider.created[0]
    assert spec.network == "allowlist"
    assert spec.egress is not None


def test_allowlist_rejected_for_public_egress_policy(client: TestClient) -> None:
    response = client.post(
        "/v1/sandboxes",
        json={"network": "public", "egress_policy": ALLOWLIST},
        headers=ACCOUNT,
    )
    assert response.status_code == 422


# ── 内部判定端点 ───────────────────────────────────────────────────────────


def _enable_internal(client: TestClient) -> None:
    settings = client.app.state.settings
    settings.internal_secret = "s3cret"
    settings.sandbox_egress_resolve_dns = False


def _check(client: TestClient, sandbox_id: str, host: str, port: int = 443):
    return client.post(
        "/internal/egress/check",
        json={"sandbox_id": sandbox_id, "host": host, "port": port},
        headers={"X-Internal-Secret": "s3cret"},
    )


def test_internal_check_requires_secret(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    _enable_internal(client)
    sandbox_provider.supports_egress_allowlist = True
    sandbox_id = _create(client).json()["id"]
    response = client.post(
        "/internal/egress/check",
        json={"sandbox_id": sandbox_id, "host": "api.example.com", "port": 443},
        headers={"X-Internal-Secret": "wrong"},
    )
    assert response.status_code == 401


def test_internal_check_allow_deny_and_audit(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    _enable_internal(client)
    sandbox_provider.supports_egress_allowlist = True
    sandbox_id = _create(client).json()["id"]

    allowed = _check(client, sandbox_id, "api.example.com")
    assert allowed.status_code == 200
    assert allowed.json()["allowed"] is True
    assert allowed.json()["reason"] == "egress.policy_allow"

    denied = _check(client, sandbox_id, "evil.example.com")
    assert denied.status_code == 200
    assert denied.json()["allowed"] is False
    assert denied.json()["reason"] == "egress.policy_default_deny"

    audit = client.get(
        "/v1/sandbox-audit",
        params={"action": "sandbox.egress"},
        headers=ACCOUNT,
    ).json()
    # 允许默认不写审计,拒绝必写
    assert audit["total"] == 1
    assert audit["items"][0]["status"] == "denied"
    assert audit["items"][0]["detail"]["host"] == "evil.example.com"


def test_internal_check_not_found(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    _enable_internal(client)
    missing = _check(client, "0" * 32, "api.example.com")
    assert missing.status_code == 404
    assert missing.json()["code"] == "sandbox.not_found"


async def test_internal_check_rejects_stopped_sandbox(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    _enable_internal(client)
    now = datetime.now(UTC)
    async with session_scope(client.app.state.session_factory) as session:
        session.add(
            SandboxInstance(
                id="a" * 32,
                account_id="t-1",
                name="bm-stopped",
                external_name="bm-stopped",
                kind="generic",
                provider="fake",
                image="python",
                network="deny",
                status="stopped",
                expires_at=now,
                last_used_at=now,
                meta={"ttl_seconds": 60},
            )
        )
    stopped = _check(client, "a" * 32, "api.example.com")
    assert stopped.status_code == 409
    assert stopped.json()["code"] == "sandbox.not_running"


# ── 计量 ──────────────────────────────────────────────────────────────────


def test_destroy_writes_usage_and_summary(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    sandbox_id = client.post(
        "/v1/sandboxes", json={"network": "deny"}, headers=ACCOUNT
    ).json()["id"]
    assert (
        client.delete(f"/v1/sandboxes/{sandbox_id}", headers=ACCOUNT).status_code == 204
    )

    usage = client.get("/v1/sandbox-usage", headers=ACCOUNT).json()
    assert usage["sandbox_count"] == 1
    assert usage["total_ms"] >= 0
    assert usage["by_network"][0]["key"] == "deny"


def test_usage_snapshot_prefers_runtime_started_at() -> None:
    """ensure 重建会复用行;计量起点必须取运行时启动,不能取 created_at。"""
    from workspace_service.services import sandbox_usage

    runtime_started = datetime(2026, 1, 2, tzinfo=UTC)
    record = SandboxInstance(
        id="a" * 32,
        account_id="t-1",
        name="bm-x",
        external_name="bm-x",
        kind="generic",
        provider="fake",
        image="python",
        network="deny",
        status="running",
        expires_at=runtime_started,
        last_used_at=runtime_started,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        meta={"runtime_started_at": runtime_started.isoformat()},
    )
    assert sandbox_usage.snapshot(record).started_at == runtime_started
