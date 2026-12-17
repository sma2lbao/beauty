"""sandboxd 出网审计事件拉取:sandboxd 客户端、游标写回、审计落库与销毁前收尾。"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from common.errors import UpstreamError
from database.session import session_scope
from fastapi.testclient import TestClient
from workspace_service.models.sandbox import SandboxInstance
from workspace_service.services import sandbox_egress
from workspace_service.services.sandbox import reap_expired
from workspace_service.services.sandbox_provider import SandboxdProvider, SandboxSpec

from tests.conftest import ACCOUNT, FakeSandboxProvider
from tests.support.sandbox_provider_sandboxd import SandboxdStub

SAMPLE_EVENTS: list[dict[str, Any]] = [
    {
        "seq": 1,
        "id": "ev-1",
        "sandbox_id": "3c68",
        "sandboxd_id": "sbx-1",
        "host": "example.com",
        "port": 443,
        "resolved_ip": "104.20.23.154",
        "decision": "allow",
        "reason": "allowed_rule",
        "rule": {"host": "example.com", "ports": [80, 443], "decision": "allow"},
        "method": "CONNECT",
        "status": 200,
        "bytes_in": 1763,
        "bytes_out": 6569,
        "duration_ms": 73,
        "started_at": 1797521991.094912,
    },
    {
        "seq": 2,
        "id": "ev-2",
        "sandbox_id": "3c68",
        "sandboxd_id": "sbx-1",
        "host": "example.org",
        "port": 443,
        "resolved_ip": None,
        "decision": "deny",
        "reason": "default_deny",
        "rule": None,
        "method": "CONNECT",
        "status": 403,
        "bytes_in": 0,
        "bytes_out": 136,
        "duration_ms": 0,
        "started_at": 1797521991.6897676,
    },
]


def _provider(stub: SandboxdStub, **overrides: object) -> SandboxdProvider:
    kwargs: dict[str, object] = {
        "base_url": "http://sandboxd.test:8088",
        "token": "sandboxd-test-token",
        "default_image": "python:3.11-slim",
        "request_timeout_seconds": 5.0,
        "transport": httpx.MockTransport(stub.handler),
    }
    kwargs.update(overrides)
    return SandboxdProvider(**kwargs)  # type: ignore[arg-type]


def _spec(**overrides: Any) -> SandboxSpec:
    base: dict[str, Any] = {
        "account_id": "acc-1",
        "name": "bm-abc",
        "kind": "generic",
        "image": "python",
        "cpus": 1.0,
        "memory_mb": 512,
        "network": "deny",
        "ttl_seconds": 900,
    }
    base.update(overrides)
    return SandboxSpec(**base)


def _json(request: httpx.Request) -> dict[str, object]:
    return json.loads(request.content)


def _attach_events(
    provider: FakeSandboxProvider,
    *,
    events: list[dict[str, Any]] | None = None,
    page_size: int | None = None,
    fail: Exception | None = None,
) -> list[tuple[int, int]]:
    """给假 provider 挂上 supports_egress_events + egress_events;返回调用记录。"""
    source = list(SAMPLE_EVENTS if events is None else events)
    calls: list[tuple[int, int]] = []
    provider.supports_egress_events = True

    async def fake_egress_events(
        name: str, *, since: int = 0, limit: int = 200
    ) -> dict[str, Any]:
        calls.append((since, limit))
        if fail is not None:
            raise fail
        pending = [event for event in source if int(event["seq"]) > since]
        size = len(pending) if page_size is None else page_size
        page = pending[:size]
        has_more = len(pending) > len(page)
        next_cursor = int(page[-1]["seq"]) if page else since
        return {"events": page, "next_cursor": next_cursor, "has_more": has_more}

    provider.egress_events = fake_egress_events  # type: ignore[method-assign]
    return calls


def _attach_stats(provider: FakeSandboxProvider, stats: dict[str, Any]) -> None:
    provider.supports_egress_events = True

    async def fake_egress_stats(name: str) -> dict[str, Any]:
        return stats

    provider.egress_stats = fake_egress_stats  # type: ignore[method-assign]


async def _load_sandbox(client: TestClient, sandbox_id: str) -> SandboxInstance:
    async with session_scope(client.app.state.session_factory) as session:
        record = await session.get(SandboxInstance, sandbox_id)
        assert record is not None
        return record


async def _sync(client: TestClient, sandbox_id: str) -> int:
    factory = client.app.state.session_factory
    provider = client.app.state.sandbox_provider
    async with session_scope(factory) as session:
        record = await session.get(SandboxInstance, sandbox_id)
        assert record is not None
        return await sandbox_egress.sync_record(session, record, provider)


def _egress_audit(client: TestClient, sandbox_id: str) -> list[dict[str, Any]]:
    response = client.get(
        "/v1/sandbox-audit",
        params={"sandbox_id": sandbox_id, "action": "sandbox.egress"},
        headers=ACCOUNT,
    )
    assert response.status_code == 200
    return response.json()["items"]


# ── sandboxd 客户端 ────────────────────────────────────────────────────────


async def test_sandboxd_egress_events_query_and_payload() -> None:
    stub = SandboxdStub()
    provider = _provider(stub, egress_supported=True)
    await provider.create(_spec(sandbox_id="ws-sbx-1"))
    stub.egress_events_payload = {
        "events": SAMPLE_EVENTS,
        "next_cursor": 2,
        "has_more": False,
    }

    page = await provider.egress_events("bm-abc", since=0, limit=10)

    request = stub.calls("GET", "/v1/sandboxes/sbx-1/egress-events")[0]
    assert stub.query(request) == {"since": "0", "limit": "10"}
    assert len(page["events"]) == 2
    assert page["next_cursor"] == 2


async def test_sandboxd_egress_events_missing_sandbox_is_empty_page() -> None:
    stub = SandboxdStub()
    stub.egress_events_status = 404
    stub.egress_events_payload = {"detail": "sandbox not found"}
    provider = _provider(stub, egress_supported=True)
    await provider.create(_spec())

    page = await provider.egress_events("bm-abc", since=5, limit=10)

    assert page == {"events": [], "next_cursor": 5, "has_more": False}


async def test_sandboxd_egress_events_bad_payload_is_provider_error() -> None:
    stub = SandboxdStub()
    stub.egress_events_payload = {"events": "nope"}
    provider = _provider(stub, egress_supported=True)
    await provider.create(_spec())

    with pytest.raises(UpstreamError) as excinfo:
        await provider.egress_events("bm-abc")

    assert excinfo.value.code == "sandbox.provider_error"


async def test_sandboxd_egress_stats() -> None:
    stub = SandboxdStub()
    stub.egress_stats_payload = {"total": 2, "allow": 1, "deny": 1}
    provider = _provider(stub, egress_supported=True)
    await provider.create(_spec())

    stats = await provider.egress_stats("bm-abc")

    request = stub.calls("GET", "/v1/sandboxes/sbx-1/egress-stats")[0]
    assert request.method == "GET"
    assert stats["total"] == 2


async def test_create_sends_sandbox_id_only_when_egress_supported() -> None:
    stub = SandboxdStub()
    old = _provider(stub)
    await old.create(_spec(sandbox_id="ws-sbx-1"))
    assert "sandbox_id" not in _json(stub.requests[0])

    upgraded_stub = SandboxdStub()
    upgraded = _provider(upgraded_stub, egress_supported=True)
    await upgraded.create(_spec(network="public", sandbox_id="ws-sbx-1"))
    assert _json(upgraded_stub.requests[0])["sandbox_id"] == "ws-sbx-1"


# ── 拉取与审计写回 ─────────────────────────────────────────────────────────


async def test_sync_record_writes_audit_and_advances_cursor(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    sandbox_id = client.post("/v1/sandboxes", json={}, headers=ACCOUNT).json()["id"]
    calls = _attach_events(sandbox_provider)

    written = await _sync(client, sandbox_id)

    assert written == 2
    assert calls == [(0, 200)]
    items = _egress_audit(client, sandbox_id)
    assert len(items) == 2
    by_host = {item["detail"]["host"]: item for item in items}
    allowed = by_host["example.com"]
    assert allowed["status"] == "success"
    assert allowed["duration_ms"] == 73
    assert allowed["detail"]["decision"] == "allow"
    assert allowed["detail"]["resolved_ip"] == "104.20.23.154"
    assert allowed["detail"]["bytes_out"] == 6569
    denied = by_host["example.org"]
    assert denied["status"] == "denied"
    assert denied["detail"]["reason"] == "default_deny"

    record = await _load_sandbox(client, sandbox_id)
    assert record.meta["egress_cursor"] == 2

    # 已推进游标后再拉不重复写
    assert await _sync(client, sandbox_id) == 0
    assert len(_egress_audit(client, sandbox_id)) == 2


async def test_sync_record_paginates_and_advances_cursor(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    sandbox_id = client.post("/v1/sandboxes", json={}, headers=ACCOUNT).json()["id"]
    calls = _attach_events(sandbox_provider, page_size=1)

    written = await _sync(client, sandbox_id)

    assert written == 2
    assert [since for since, _ in calls] == [0, 1]
    assert len(_egress_audit(client, sandbox_id)) == 2


async def test_destroy_pulls_final_events_before_runtime_is_gone(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    sandbox_id = client.post("/v1/sandboxes", json={}, headers=ACCOUNT).json()["id"]
    _attach_events(sandbox_provider)
    _attach_stats(
        sandbox_provider,
        {
            "allow": 2,
            "deny": 1,
            "bytes_in": 100,
            "bytes_out": 250,
            "total": 3,
        },
    )

    deleted = client.delete(f"/v1/sandboxes/{sandbox_id}", headers=ACCOUNT)

    assert deleted.status_code == 204
    assert len(_egress_audit(client, sandbox_id)) == 2
    assert sandbox_provider.destroyed
    usage = client.get("/v1/sandbox-usage", headers=ACCOUNT).json()
    assert usage["egress_allow"] == 2
    assert usage["egress_deny"] == 1
    assert usage["egress_bytes_in"] == 100
    assert usage["egress_bytes_out"] == 250


async def test_destroy_pull_failure_does_not_block_destroy(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    sandbox_id = client.post("/v1/sandboxes", json={}, headers=ACCOUNT).json()["id"]
    name = (await _load_sandbox(client, sandbox_id)).external_name
    _attach_events(
        sandbox_provider, fail=UpstreamError("sandbox.provider_error", "down")
    )

    deleted = client.delete(f"/v1/sandboxes/{sandbox_id}", headers=ACCOUNT)

    assert deleted.status_code == 204
    assert sandbox_provider.destroyed == [name]


async def test_pull_running_pulls_once_per_new_events(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    sandbox_id = client.post("/v1/sandboxes", json={}, headers=ACCOUNT).json()["id"]
    calls = _attach_events(sandbox_provider)
    factory = client.app.state.session_factory

    first = await sandbox_egress.pull_running(factory, sandbox_provider)
    second = await sandbox_egress.pull_running(factory, sandbox_provider)

    assert first == 2
    assert second == 0
    assert len(calls) == 2
    assert len(_egress_audit(client, sandbox_id)) == 2


async def test_pull_running_skips_unsupported_provider(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    sandbox_id = client.post("/v1/sandboxes", json={}, headers=ACCOUNT).json()["id"]
    factory = client.app.state.session_factory

    assert await sandbox_egress.pull_running(factory, sandbox_provider) == 0
    assert _egress_audit(client, sandbox_id) == []


async def test_reap_pulls_final_events_before_destroy(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    sandbox_id = client.post("/v1/sandboxes", json={}, headers=ACCOUNT).json()["id"]
    _attach_events(sandbox_provider)
    _attach_stats(
        sandbox_provider, {"allow": 1, "deny": 0, "bytes_in": 10, "bytes_out": 20}
    )
    factory = client.app.state.session_factory
    async with session_scope(factory) as session:
        record = await session.get(SandboxInstance, sandbox_id)
        assert record is not None
        record.expires_at = datetime.now(UTC) - timedelta(seconds=1)

    settings = client.app.state.settings
    reaped = await reap_expired(factory, sandbox_provider, settings)

    assert reaped == 1
    assert len(_egress_audit(client, sandbox_id)) == 2
    usage = client.get("/v1/sandbox-usage", headers=ACCOUNT).json()
    assert usage["egress_allow"] == 1
    assert usage["egress_bytes_out"] == 20
