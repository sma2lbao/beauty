"""自动化生命周期补测:校验、人工介入暂停、退避/自动暂停、错过策略、队列解锁、
事件合流/链深、派发失败与预算边界。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from agent_orchestrator.models.automation import (
    Automation,
    AutomationOccurrence,
)
from agent_orchestrator.models.runs import Run
from agent_orchestrator.repositories import NotificationRepository
from agent_orchestrator.services import run_quota
from agent_orchestrator.services import usage as usage_service
from agent_orchestrator.services.automations import dispatch as dispatch_service
from agent_orchestrator.services.automations import scheduler as scheduler_service
from agent_orchestrator.services.run_events import append_event
from common.errors import QuotaExceededError
from database.session import session_scope
from sqlalchemy import select

from tests.conftest import ACCOUNT, FakeLLM, _client

ACCOUNT_ID = "t-1"


def _auto_client(tmp_path, **overrides: Any):
    tmp_path.mkdir(parents=True, exist_ok=True)
    return _client(
        tmp_path,
        FakeLLM([]),
        automations_enabled=True,
        automation_tick_interval_seconds=0.0,
        **overrides,
    )


def _create(
    client,
    *,
    name: str = "自动化",
    triggers: list[dict[str, Any]] | None = None,
    **overrides: Any,
):
    payload: dict[str, Any] = {
        "name": name,
        "title_template": "自动:{{automation.name}}",
        "goal_template": "任务 {{trigger.kind}}",
        "triggers": triggers or [{"kind": "event", "event_type": "run.completed.v1"}],
    }
    payload.update(overrides)
    resp = client.post("/api/v1/automations", json=payload, headers=ACCOUNT)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _seed_run_event(
    factory,
    event_type: str,
    payload: dict[str, Any] | None = None,
    *,
    status: str = "completed",
    source_automation_id: str | None = None,
    source_occurrence_id: str | None = None,
) -> str:
    async with session_scope(factory) as session:
        run = Run(
            account_id=ACCOUNT_ID,
            title="源任务",
            goal="seed",
            status=status,
            source_automation_id=source_automation_id,
            source_occurrence_id=source_occurrence_id,
        )
        session.add(run)
        await session.flush()
        await append_event(session, run, event_type, payload or {})
        return run.id


async def _occurrences(factory, automation_id: str) -> list[AutomationOccurrence]:
    async with session_scope(factory) as session:
        return list(
            await session.scalars(
                select(AutomationOccurrence)
                .where(AutomationOccurrence.automation_id == automation_id)
                .order_by(AutomationOccurrence.created_at, AutomationOccurrence.id)
            )
        )


async def _automation(factory, automation_id: str) -> Automation:
    async with session_scope(factory) as session:
        row = await session.get(Automation, automation_id)
        assert row is not None
        return row


async def _state(factory, automation_id: str):
    async with session_scope(factory) as session:
        row = await session.get(Automation, automation_id)
        assert row is not None
        automation = SimpleNamespace(
            status=row.status,
            paused_reason=row.paused_reason,
            consecutive_failures=row.consecutive_failures,
            backoff_until=row.backoff_until,
        )
        notes = list(
            await session.scalars(
                select(NotificationRepository.model).where(
                    NotificationRepository.model.account_id == ACCOUNT_ID
                )
            )
        )
        summary = [
            SimpleNamespace(
                kind=note.kind,
                dedupe_key=note.dedupe_key,
                payload=dict(note.payload or {}),
            )
            for note in notes
        ]
        return automation, summary


def test_preview与创建校验错误码(tmp_path) -> None:
    with _auto_client(tmp_path) as client:
        preview = client.post(
            "/api/v1/automations/preview",
            json={
                "kind": "cron",
                "cron_expr": "0 8 * * *",
                "timezone": "Asia/Shanghai",
            },
            headers=ACCOUNT,
        )
        assert preview.status_code == 200
        assert len(preview.json()["next_runs"]) == 5
        bad = client.post(
            "/api/v1/automations/preview",
            json={"kind": "cron", "cron_expr": "61 * * * *", "timezone": "UTC"},
            headers=ACCOUNT,
        )
        assert bad.status_code == 400
        assert bad.json()["code"] == "automation.invalid_schedule"

        bad_template = client.post(
            "/api/v1/automations",
            json={
                "name": "坏模板",
                "title_template": "{{bad.placeholder}}",
                "goal_template": "x",
                "triggers": [{"kind": "api"}],
            },
            headers=ACCOUNT,
        )
        assert bad_template.status_code == 400
        assert bad_template.json()["code"] == "automation.invalid_template"

        mismatch = client.post(
            "/api/v1/automations",
            json={
                "name": "字段不匹配",
                "title_template": "t",
                "goal_template": "g",
                "triggers": [
                    {
                        "kind": "cron",
                        "cron_expr": "0 8 * * *",
                        "timezone": "UTC",
                        "event_type": "run.completed.v1",
                    }
                ],
            },
            headers=ACCOUNT,
        )
        assert mismatch.status_code == 400
        assert mismatch.json()["code"] == "automation.invalid_trigger"

        bad_queue = client.post(
            "/api/v1/automations",
            json={
                "name": "队列错",
                "title_template": "t",
                "goal_template": "g",
                "overflow_policy": "queue",
                "max_queue_depth": 0,
                "triggers": [{"kind": "api"}],
            },
            headers=ACCOUNT,
        )
        assert bad_queue.status_code == 400
        assert bad_queue.json()["code"] == "automation.invalid_trigger"


def test_等待人工确认暂停与恢复409_完成后可恢复(tmp_path) -> None:
    with _auto_client(tmp_path) as client:
        created = _create(client)
        automation_id = created["id"]
        factory = client.app.state.session_factory
        container = client.app.state.container
        base = datetime.now(UTC)

        async def open_run() -> str:
            await _seed_run_event(factory, "run.completed.v1", {"subject": "a"})
            await scheduler_service.tick_once(container, now=base)
            rows = await _occurrences(factory, automation_id)
            assert rows and rows[0].run_id
            run_id = rows[0].run_id
            async with session_scope(factory) as session:
                run = await session.get(Run, run_id)
                run.status = "awaiting_confirmation"
            await scheduler_service.tick_once(
                container, now=base + timedelta(seconds=1)
            )
            return run_id

        run_id = asyncio.run(open_run())
        automation_state, notes = asyncio.run(_state(factory, automation_id))
        assert automation_state.status == "paused"
        assert automation_state.paused_reason == "needs_attention"
        assert any(
            note.kind == "automation.status"
            and note.payload.get("paused_reason") == "needs_attention"
            for note in notes
        )
        resume = client.post(
            f"/api/v1/automations/{automation_id}/resume", headers=ACCOUNT
        )
        assert resume.status_code == 409
        assert resume.json()["code"] == "automation.needs_attention"
        assert resume.json()["details"]["run_id"] == run_id

        async def complete() -> None:
            async with session_scope(factory) as session:
                run = await session.get(Run, run_id)
                run.status = "completed"
            await scheduler_service.tick_once(
                container, now=base + timedelta(seconds=2)
            )

        asyncio.run(complete())
        rows = asyncio.run(_occurrences(factory, automation_id))
        assert [row.status for row in rows] == ["succeeded"]
        resumed = client.post(
            f"/api/v1/automations/{automation_id}/resume", headers=ACCOUNT
        )
        assert resumed.status_code == 200
        assert resumed.json()["status"] == "active"


def test_失败退避跳过与达到阈值自动暂停并通知(tmp_path) -> None:
    with _auto_client(tmp_path) as client:
        created = _create(client)
        automation_id = created["id"]
        factory = client.app.state.session_factory
        container = client.app.state.container
        base = datetime.now(UTC)

        async def fail_first() -> None:
            await _seed_run_event(factory, "run.completed.v1", {})
            await scheduler_service.tick_once(container, now=base)
            rows = await _occurrences(factory, automation_id)
            run_id = rows[0].run_id
            async with session_scope(factory) as session:
                run = await session.get(Run, run_id)
                run.status = "failed"
                run.status_reason = "boom"
            await scheduler_service.tick_once(
                container, now=base + timedelta(seconds=1)
            )

        asyncio.run(fail_first())
        automation_state, _ = asyncio.run(_state(factory, automation_id))
        assert automation_state.consecutive_failures == 1
        assert automation_state.backoff_until is not None

        async def in_backoff() -> None:
            await _seed_run_event(factory, "run.completed.v1", {})
            await scheduler_service.tick_once(
                container, now=base + timedelta(seconds=2)
            )

        asyncio.run(in_backoff())
        rows = asyncio.run(_occurrences(factory, automation_id))
        assert rows[-1].status == "skipped"
        assert rows[-1].error_code == "automation.failure_backoff"

    with _auto_client(
        tmp_path / "pause", automation_max_consecutive_failures=1
    ) as client:
        created = _create(client, name="阈值一")
        automation_id = created["id"]
        factory = client.app.state.session_factory
        container = client.app.state.container
        base = datetime.now(UTC)

        async def auto_pause() -> None:
            await _seed_run_event(factory, "run.completed.v1", {})
            await scheduler_service.tick_once(container, now=base)
            rows = await _occurrences(factory, automation_id)
            async with session_scope(factory) as session:
                run = await session.get(Run, rows[0].run_id)
                run.status = "failed"
            await scheduler_service.tick_once(
                container, now=base + timedelta(seconds=1)
            )

        asyncio.run(auto_pause())
        automation_state, notes = asyncio.run(_state(factory, automation_id))
        assert automation_state.status == "paused"
        assert automation_state.paused_reason == "failures"
        assert any(note.payload.get("paused_reason") == "failures" for note in notes)
        resumed = client.post(
            f"/api/v1/automations/{automation_id}/resume", headers=ACCOUNT
        )
        assert resumed.status_code == 200
        assert resumed.json()["consecutive_failures"] == 0


def test_once错过策略_skip与fire_once(tmp_path) -> None:
    with _auto_client(tmp_path) as client:
        past = datetime.now(UTC) - timedelta(seconds=1000)
        first = _create(
            client,
            name="跳过",
            triggers=[
                {
                    "kind": "once",
                    "run_at": past.isoformat(),
                    "misfire_policy": "skip",
                }
            ],
        )
        second = _create(
            client,
            name="补跑",
            triggers=[
                {
                    "kind": "once",
                    "run_at": past.isoformat(),
                    "misfire_policy": "fire_once",
                }
            ],
        )
        factory = client.app.state.session_factory
        container = client.app.state.container
        now = datetime.now(UTC)

        async def scenario() -> None:
            await scheduler_service.tick_once(container, now=now)
            skip_rows = await _occurrences(factory, first["id"])
            assert [row.status for row in skip_rows] == ["skipped"]
            assert skip_rows[0].error_code == "automation.missed"
            assert (await _automation(factory, first["id"])).status == "done"
            fire_rows = await _occurrences(factory, second["id"])
            assert [row.status for row in fire_rows] == ["running"]
            assert (await _automation(factory, second["id"])).status == "done"
            async with session_scope(factory) as session:
                notes = list(
                    await session.scalars(
                        select(NotificationRepository.model).where(
                            NotificationRepository.model.account_id == ACCOUNT_ID,
                        )
                    )
                )
                assert any(note.dedupe_key.startswith("missed:") for note in notes)

        asyncio.run(scenario())


def test_队列解锁与触发器更新停用(tmp_path) -> None:
    with _auto_client(tmp_path) as client:
        created = _create(
            client,
            name="排队",
            max_concurrent_runs=1,
            overflow_policy="queue",
            max_queue_depth=1,
        )
        automation_id = created["id"]
        trigger_id = created["triggers"][0]["id"]
        factory = client.app.state.session_factory
        container = client.app.state.container
        base = datetime.now(UTC)

        async def seed_two() -> None:
            for index in range(2):
                await _seed_run_event(factory, "run.completed.v1", {"i": index})
            await scheduler_service.tick_once(container, now=base)
            rows = await _occurrences(factory, automation_id)
            assert sorted(row.status for row in rows) == ["queued", "running"]
            running = next(row for row in rows if row.status == "running")
            async with session_scope(factory) as session:
                run = await session.get(Run, running.run_id)
                run.status = "completed"
            await scheduler_service.tick_once(
                container, now=base + timedelta(seconds=1)
            )
            await scheduler_service.tick_once(
                container, now=base + timedelta(seconds=2)
            )
            rows = await _occurrences(factory, automation_id)
            assert any(row.status == "running" for row in rows)
            assert not any(row.status == "queued" for row in rows)

        asyncio.run(seed_two())
        disabled = client.patch(
            f"/api/v1/automations/{automation_id}/triggers/{trigger_id}",
            json={"enabled": False},
            headers=ACCOUNT,
        )
        assert disabled.status_code == 200
        assert disabled.json()["enabled"] is False
        detail = client.get(
            f"/api/v1/automations/{automation_id}", headers=ACCOUNT
        ).json()
        assert detail["triggers"][0]["next_run_at"] is None
        only = client.delete(
            f"/api/v1/automations/{automation_id}/triggers/{trigger_id}",
            headers=ACCOUNT,
        )
        assert only.status_code == 400
        assert only.json()["code"] == "automation.invalid_trigger"


def test_事件合流与链深拦截(tmp_path) -> None:
    with _auto_client(tmp_path) as client:
        created = _create(
            client,
            name="合流",
            goal_template="{{payload.subject}}/{{events.count}}",
            triggers=[
                {
                    "kind": "event",
                    "event_type": "run.completed.v1",
                    "coalesce_window_seconds": 60,
                }
            ],
        )
        automation_id = created["id"]
        factory = client.app.state.session_factory
        container = client.app.state.container
        now = datetime.now(UTC)

        async def coalesce() -> None:
            await _seed_run_event(factory, "run.completed.v1", {"subject": "a"})
            await _seed_run_event(factory, "run.completed.v1", {"subject": "b"})
            await scheduler_service.tick_once(container, now=now)
            rows = await _occurrences(factory, automation_id)
            assert len(rows) == 1
            assert rows[0].goal == "b/2"
            assert len(rows[0].source_event_ids) == 2

        asyncio.run(coalesce())

    with _auto_client(tmp_path / "depth") as client:
        created = _create(client, name="链深")
        automation_id = created["id"]
        factory = client.app.state.session_factory
        container = client.app.state.container

        async def chain() -> None:
            deep_id = "deep-occ"
            async with session_scope(factory) as session:
                session.add(
                    AutomationOccurrence(
                        id=deep_id,
                        account_id=ACCOUNT_ID,
                        automation_id=automation_id,
                        trigger_source="manual",
                        dedupe_key="manual:seed-depth",
                        title="深",
                        goal="深",
                        run_config={},
                        source_event_ids=[],
                        depth=5,
                        status="skipped",
                    )
                )
                await session.flush()
            await _seed_run_event(
                factory,
                "run.completed.v1",
                {},
                source_automation_id="other-automation",
                source_occurrence_id=deep_id,
            )
            await scheduler_service.tick_once(container, now=datetime.now(UTC))
            rows = await _occurrences(factory, automation_id)
            assert any(row.error_code == "automation.chain_depth" for row in rows)

        asyncio.run(chain())


def test_派发瞬时失败与配额跳过(tmp_path, monkeypatch) -> None:
    with _auto_client(tmp_path, automation_dispatch_max_attempts=1) as client:
        created = _create(client, name="瞬时失败")
        automation_id = created["id"]
        factory = client.app.state.session_factory
        container = client.app.state.container

        async def boom(*_args, **_kwargs):
            raise RuntimeError("db down")

        monkeypatch.setattr(dispatch_service.runs_service, "create_run", boom)

        async def run_once() -> None:
            await _seed_run_event(factory, "run.completed.v1", {})
            await scheduler_service.tick_once(container, now=datetime.now(UTC))

        asyncio.run(run_once())
        rows = asyncio.run(_occurrences(factory, automation_id))
        assert rows[0].status == "failed"
        assert rows[0].error_code == "automation.run_create_failed"
        automation_state, notes = asyncio.run(_state(factory, automation_id))
        assert automation_state.consecutive_failures == 1
        assert automation_state.backoff_until is not None
        assert any(note.dedupe_key.startswith("dispatch:") for note in notes)

    with _auto_client(tmp_path / "quota") as client:
        created = _create(client, name="配额")
        automation_id = created["id"]
        factory = client.app.state.session_factory
        container = client.app.state.container

        async def quota(*_args, **_kwargs):
            raise QuotaExceededError("quota.monthly_tokens_exceeded", "quota")

        monkeypatch.setattr(dispatch_service.runs_service, "create_run", quota)

        async def run_once() -> None:
            await _seed_run_event(factory, "run.completed.v1", {})
            await scheduler_service.tick_once(container, now=datetime.now(UTC))

        asyncio.run(run_once())
        rows = asyncio.run(_occurrences(factory, automation_id))
        assert rows[0].status == "skipped"
        assert rows[0].error_code == "quota.monthly_tokens_exceeded"
        automation_state, _ = asyncio.run(_state(factory, automation_id))
        assert automation_state.status == "paused"
        assert automation_state.paused_reason == "quota"
        assert automation_state.consecutive_failures == 0


def test_预算边界按run累计历史用量(tmp_path) -> None:
    with _auto_client(tmp_path) as client:
        factory = client.app.state.session_factory

        async def scenario() -> None:
            async with session_scope(factory) as session:
                run = Run(
                    account_id=ACCOUNT_ID,
                    title="预算",
                    goal="g",
                    status="running",
                    token_budget=100,
                    cost_budget_usd=0.5,
                )
                session.add(run)
                await session.flush()
                async with run_quota._usage_boundary(session, run):
                    usage_service.record(
                        usage_service.UsageSample(
                            model="m",
                            prompt_tokens=50,
                            completion_tokens=50,
                            total_tokens=100,
                            cost_usd=0.2,
                        )
                    )
                    with pytest.raises(usage_service.TokenBudgetExceeded):
                        usage_service.check_budget()

        asyncio.run(scenario())


def test_plan_job对自动化run自动入队approve(monkeypatch) -> None:
    from agent_orchestrator.services import jobs_worker

    recorded: list[tuple[Any, ...]] = []

    async def fake_plan(*_args, **_kwargs):
        return SimpleNamespace(auto_approve_plan=True, status="awaiting_approval")

    async def fake_enqueue(
        session, account_id: str, kind: str, run_id: str, **kwargs: Any
    ):
        recorded.append((session, account_id, kind, run_id, kwargs))
        return SimpleNamespace(id="job-approve")

    monkeypatch.setattr(jobs_worker.runs_service, "plan_run", fake_plan)
    monkeypatch.setattr(jobs_worker.jobs_service, "enqueue", fake_enqueue)
    container = SimpleNamespace(
        run_graph=object(),
        artifact_store=None,
        workspace_client=None,
        artifact_downloader=None,
        context_pipeline=None,
        settings=SimpleNamespace(artifact_download_max_files=10),
    )
    job = SimpleNamespace(
        kind="plan",
        attempts=1,
        account_id="a1",
        run_id="r1",
        payload={},
        id="j1",
    )
    session = object()
    asyncio.run(jobs_worker._dispatch(container, session, job))
    assert recorded == [(session, "a1", "approve", "r1", {"payload": {"auto": True}})]
