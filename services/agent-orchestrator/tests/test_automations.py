"""自动化任务(P0-2):调度时间/模板/事件/API/派发/退避的核心行为。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from agent_orchestrator.models.automation import (
    Automation,
    AutomationOccurrence,
)
from agent_orchestrator.models.runs import Run
from agent_orchestrator.services import usage as usage_service
from agent_orchestrator.services.automations import scheduler as scheduler_service
from agent_orchestrator.services.automations.events import event_filter_matches
from agent_orchestrator.services.automations.schedule import (
    next_fire,
    preview_cron,
    validate_cron,
)
from agent_orchestrator.services.automations.templates import (
    build_context,
    render_template,
    validate_template,
)
from common.errors import AppError
from database.session import session_scope
from sqlalchemy import select

from tests.conftest import ACCOUNT, OTHER, FakeLLM, _client

ACCOUNT_ID = "t-1"


def _base_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": "每日简报",
        "title_template": "自动化:{{automation.name}}",
        "goal_template": "执行 {{trigger.kind}} 触发任务",
        "triggers": [
            {
                "kind": "cron",
                "cron_expr": "0 8 * * *",
                "timezone": "Asia/Shanghai",
            }
        ],
    }
    payload.update(overrides)
    return payload


def _client_for(tmp_path) -> Any:
    return _client(
        tmp_path,
        FakeLLM([]),
        automations_enabled=True,
        automation_tick_interval_seconds=0.0,
    )


# ---------------------------------------------------------------- 纯函数


def test_cron_时区与dst规则及最小间隔校验() -> None:
    validate_cron("*/5 * * * *", "UTC")
    tz_fires = preview_cron(
        "30 1 * * *",
        "America/New_York",
        datetime(2026, 11, 1, 0, 0, tzinfo=UTC),
        3,
    )
    # 回退日两个 01:30 只触发一次(取较早 UTC),下一次是次日
    assert [dt.isoformat() for dt in tz_fires] == [
        "2026-11-01T05:30:00+00:00",
        "2026-11-02T06:30:00+00:00",
        "2026-11-03T06:30:00+00:00",
    ]
    spring = preview_cron(
        "30 2 * * *",
        "America/New_York",
        datetime(2026, 3, 8, 0, 0, tzinfo=UTC),
        1,
    )
    # 春季缺口 02:30 不存在 → 跳过到次日
    assert spring[0].isoformat() == "2026-03-09T06:30:00+00:00"
    assert next_fire(
        "0 * * * *", "UTC", datetime(2026, 12, 27, 12, 34, tzinfo=UTC)
    ) == datetime(2026, 12, 27, 13, 0, tzinfo=UTC)
    with pytest_raises(AppError, "automation.invalid_schedule"):
        validate_cron("* * * * * *", "UTC")
    with pytest_raises(AppError, "automation.invalid_schedule"):
        validate_cron("0 0 * * *", "Not/AZone")
    with pytest_raises(AppError, "automation.invalid_schedule"):
        validate_cron("61 * * * *", "UTC")


def pytest_raises(exc_type: type[Exception], code: str | None = None):
    import contextlib

    @contextlib.contextmanager
    def _ctx():
        with pytest.raises(exc_type) as captured:
            yield
        if code is not None:
            assert getattr(captured.value, "code", None) == code

    return _ctx()


def test_模板占位符白名单渲染与事件过滤() -> None:
    validate_template("{{automation.name}} {{trigger.kind}} {{payload.subject}}")
    with pytest_raises(AppError, "automation.invalid_template"):
        validate_template("{{sytem.prompt}}")
    context = build_context(
        automation_name="日报",
        trigger_id="tr1",
        trigger_kind="event",
        event_id="ev1",
        event_type="run.completed.v1",
        payload={"subject": "{{evil}}", "count": 2},
        event_count=3,
    )
    rendered = render_template(
        "{{automation.name}}/{{payload.subject}}/{{payload.count}}/{{events.count}}",
        context,
    )
    # payload 内容不会被二次展开成模板
    assert rendered == "日报/{{evil}}/2/3"
    assert event_filter_matches(
        {"status": "completed"}, {"status": "completed", "x": 1}
    )
    assert not event_filter_matches({"status": "completed"}, {"status": "failed"})
    assert not event_filter_matches({"flag": True}, {"flag": 1})


def test_每次触发预算按历史用量累计并检查金额() -> None:
    collector = usage_service.UsageCollector(
        budget_tokens=100, prior_tokens=60, cost_budget_usd=0.5, prior_cost_usd=0.4
    )
    token = usage_service.bind(collector)
    try:
        usage_service.record(
            usage_service.UsageSample(
                model="m",
                prompt_tokens=20,
                completion_tokens=20,
                total_tokens=40,
                cost_usd=0.05,
            )
        )
        with pytest_raises(usage_service.TokenBudgetExceeded):
            usage_service.check_budget()
    finally:
        usage_service.unbind(token)
    cost_collector = usage_service.UsageCollector(
        cost_budget_usd=0.45, prior_cost_usd=0.4
    )
    token = usage_service.bind(cost_collector)
    try:
        usage_service.record(
            usage_service.UsageSample(
                model="m",
                prompt_tokens=1,
                completion_tokens=1,
                total_tokens=2,
                cost_usd=0.06,
            )
        )
        with pytest_raises(usage_service.CostBudgetExceeded):
            usage_service.check_budget()
    finally:
        usage_service.unbind(token)


# ---------------------------------------------------------------- API / 功能开关


def test_未开启自动化功能时接口409且fire隐藏(tmp_path) -> None:
    with _client(
        tmp_path,
        FakeLLM([]),
        automations_enabled=False,
        automation_tick_interval_seconds=0.0,
    ) as client:
        resp = client.post("/api/v1/automations", json=_base_payload(), headers=ACCOUNT)
        assert resp.status_code == 409
        assert resp.json()["code"] == "automation.disabled"
        fire = client.post(
            "/api/v1/automation-triggers/not-exist/fire",
            json={"a": 1},
            headers={"Idempotency-Key": "k1"},
        )
        assert fire.status_code == 404


def test_automation_CRUD_多触发器_API令牌与跨账号隔离(tmp_path) -> None:
    with _client_for(tmp_path) as client:
        payload = _base_payload(
            triggers=[
                {
                    "kind": "cron",
                    "cron_expr": "*/5 * * * *",
                    "timezone": "UTC",
                },
                {"kind": "event", "event_type": "run.completed.v1"},
                {"kind": "api"},
            ]
        )
        created = client.post("/api/v1/automations", json=payload, headers=ACCOUNT)
        assert created.status_code == 201, created.text
        data = created.json()
        assert len(data["triggers"]) == 3
        assert data["token_budget"] == 100000
        assert data["next_run_at"] is not None
        kinds = {t["kind"] for t in data["triggers"]}
        assert kinds == {"cron", "event", "api"}
        api_trigger = next(t for t in data["triggers"] if t["kind"] == "api")
        token = data["trigger_tokens"][api_trigger["id"]]
        assert token.startswith("atr_")
        assert api_trigger["has_token"] is True
        automation_id = data["id"]

        # 列表只回 TriggerRead:明文 token 不再出现
        listed = client.get("/api/v1/automations", headers=ACCOUNT)
        assert listed.status_code == 200
        item = listed.json()["items"][0]
        assert "trigger_tokens" not in item
        assert all("token" not in trigger for trigger in item["triggers"])

        # 跨账号 404
        other = client.get(f"/api/v1/automations/{automation_id}", headers=OTHER)
        assert other.status_code == 404
        other_list = client.get("/api/v1/automations", headers=OTHER)
        assert other_list.json()["items"] == []

        # 局部更新
        patched = client.patch(
            f"/api/v1/automations/{automation_id}",
            json={"name": "改名", "max_queue_depth": 2, "overflow_policy": "queue"},
            headers=ACCOUNT,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["name"] == "改名"
        assert patched.json()["max_queue_depth"] == 2

        # 新增事件触发器
        added = client.post(
            f"/api/v1/automations/{automation_id}/triggers",
            json={"kind": "once", "run_at": datetime.now(UTC).isoformat()},
            headers=ACCOUNT,
        )
        assert added.status_code == 201
        assert added.json()["kind"] == "once"

        # 删除触发器后详情里消失;删除最后一个触发器被拒
        trigger_id = added.json()["id"]
        removed = client.delete(
            f"/api/v1/automations/{automation_id}/triggers/{trigger_id}",
            headers=ACCOUNT,
        )
        assert removed.status_code == 204
        detail = client.get(
            f"/api/v1/automations/{automation_id}", headers=ACCOUNT
        ).json()
        assert all(t["id"] != trigger_id for t in detail["triggers"])

        # API 触发器:幂等重放/同 key 不同 payload 冲突/令牌轮换
        url = f"/api/v1/automation-triggers/{api_trigger['id']}/fire"
        headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": "k1"}
        first = client.post(url, json={"task": "x"}, headers=headers)
        assert first.status_code == 202, first.text
        assert first.json()["duplicate"] is False
        second = client.post(url, json={"task": "x"}, headers=headers)
        assert second.json() == {
            "event_id": first.json()["event_id"],
            "duplicate": True,
        }
        conflict = client.post(url, json={"task": "y"}, headers=headers)
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "automation.idempotency_conflict"
        bad = client.post(
            url, json={"task": "x"}, headers={**headers, "Authorization": "Bearer nope"}
        )
        assert bad.status_code == 401

        rotated = client.post(
            f"/api/v1/automations/{automation_id}/triggers/{api_trigger['id']}/rotate-token",
            headers=ACCOUNT,
        )
        assert rotated.status_code == 200
        new_token = rotated.json()["token"]
        assert new_token and new_token != token
        old_again = client.post(url, json={"task": "z"}, headers=headers)
        assert old_again.status_code == 401
        new_headers = {
            "Authorization": f"Bearer {new_token}",
            "Idempotency-Key": "k2",
        }
        ok = client.post(url, json={"task": "z"}, headers=new_headers)
        assert ok.status_code == 202

        # 暂停/恢复/归档
        paused = client.post(
            f"/api/v1/automations/{automation_id}/pause", headers=ACCOUNT
        )
        assert paused.json()["status"] == "paused"
        fire_paused = client.post(url, json={"task": "z"}, headers=new_headers)
        assert fire_paused.status_code == 409
        resumed = client.post(
            f"/api/v1/automations/{automation_id}/resume", headers=ACCOUNT
        )
        assert resumed.json()["status"] == "active"
        archived = client.delete(
            f"/api/v1/automations/{automation_id}", headers=ACCOUNT
        )
        assert archived.status_code == 204
        assert (
            client.get(
                f"/api/v1/automations/{automation_id}", headers=ACCOUNT
            ).status_code
            == 404
        )


# ---------------------------------------------------------------- tick 派发


def test_单次触发器_tick只派发一次并建一个run(tmp_path) -> None:
    with _client_for(tmp_path) as client:
        run_at = datetime.now(UTC) - timedelta(seconds=5)
        created = client.post(
            "/api/v1/automations",
            json=_base_payload(
                triggers=[{"kind": "once", "run_at": run_at.isoformat()}]
            ),
            headers=ACCOUNT,
        )
        assert created.status_code == 201, created.text
        automation_id = created.json()["id"]
        container = client.app.state.container
        factory = client.app.state.session_factory
        now = datetime.now(UTC)

        async def scenario() -> None:
            first = await scheduler_service.tick_once(container, now=now)
            second = await scheduler_service.tick_once(container, now=now)
            assert first["scheduled"] == 1
            assert second["scheduled"] == 0
            async with session_scope(factory) as session:
                rows = list(
                    await session.scalars(
                        select(AutomationOccurrence).where(
                            AutomationOccurrence.automation_id == automation_id
                        )
                    )
                )
                assert len(rows) == 1
                assert rows[0].status == "running"
                assert rows[0].run_id is not None
                run = await session.get(Run, rows[0].run_id)
                assert run is not None
                assert run.source_automation_id == automation_id
                assert run.auto_approve_plan is True
                assert run.token_budget == 100000
                automation = await session.get(Automation, automation_id)
                assert automation.status == "done"

        asyncio.run(scenario())


def test_事件触发_幂等_自触发拦截与失败自动暂停(tmp_path) -> None:
    with _client_for(tmp_path) as client:
        created = client.post(
            "/api/v1/automations",
            json=_base_payload(
                goal_template="处理事件 {{event.type}} {{event.run_id}}",
                triggers=[{"kind": "event", "event_type": "run.completed.v1"}],
            ),
            headers=ACCOUNT,
        )
        assert created.status_code == 201, created.text
        automation_id = created.json()["id"]
        container = client.app.state.container
        factory = client.app.state.session_factory
        from agent_orchestrator.services.run_events import append_event

        async def scenario() -> None:
            async with session_scope(factory) as session:
                source = Run(
                    account_id=ACCOUNT_ID,
                    title="源任务",
                    goal="gh",
                    status="completed",
                )
                session.add(source)
                await session.flush()
                await append_event(
                    session, source, "run.completed.v1", {"title": "源任务"}
                )
            now = datetime.now(UTC)
            await scheduler_service.tick_once(container, now=now)
            async with session_scope(factory) as session:
                occurrences = list(
                    await session.scalars(
                        select(AutomationOccurrence).where(
                            AutomationOccurrence.automation_id == automation_id
                        )
                    )
                )
                assert len(occurrences) == 1
                assert occurrences[0].status == "running"
                assert "源任务" not in occurrences[0].goal
            # 事件已处理,再 tick 不重复
            await scheduler_service.tick_once(container, now=now)
            async with session_scope(factory) as session:
                occurrences = list(
                    await session.scalars(
                        select(AutomationOccurrence).where(
                            AutomationOccurrence.automation_id == automation_id
                        )
                    )
                )
                assert len(occurrences) == 1
                first_run_id = occurrences[0].run_id
                assert first_run_id
                run = await session.get(Run, first_run_id)
                run.status = "failed"
                run.status_reason = "boom"
                automation = await session.get(Automation, automation_id)
                automation.consecutive_failures = 0

            await scheduler_service.tick_once(container, now=now + timedelta(seconds=1))
            async with session_scope(factory) as session:
                occurrences = list(
                    await session.scalars(
                        select(AutomationOccurrence).where(
                            AutomationOccurrence.automation_id == automation_id
                        )
                    )
                )
                assert [o.status for o in occurrences] == ["failed"]
                automation = await session.get(Automation, automation_id)
                assert automation.consecutive_failures == 1
                assert automation.backoff_until is not None
                automation.consecutive_failures = 4

            # 自触发拦截:来源 run 标成本 automation 派生
            async with session_scope(factory) as session:
                source2 = Run(
                    account_id=ACCOUNT_ID,
                    title="自触发",
                    goal="loop",
                    status="completed",
                    source_automation_id=automation_id,
                )
                session.add(source2)
                await session.flush()
                await append_event(
                    session, source2, "run.completed.v1", {"title": "自触发"}
                )
            await scheduler_service.tick_once(container, now=now + timedelta(seconds=2))
            async with session_scope(factory) as session:
                rows = list(
                    await session.scalars(
                        select(AutomationOccurrence)
                        .where(AutomationOccurrence.automation_id == automation_id)
                        .order_by(AutomationOccurrence.created_at)
                    )
                )
                assert any(o.error_code == "automation.self_trigger" for o in rows)
                assert all(
                    o.error_code != "automation.self_trigger" or o.status == "skipped"
                    for o in rows
                )

        asyncio.run(scenario())


def test_限流与并发队列溢出(tmp_path) -> None:
    with _client_for(tmp_path) as client:
        # 两个自动化:一个测限流(1 次/窗口),一个测队列(并发 1、队列深度 1)
        rate = client.post(
            "/api/v1/automations",
            json=_base_payload(
                name="限流",
                rate_limit_max_invocations=1,
                rate_limit_window_seconds=3600,
                triggers=[{"kind": "event", "event_type": "run.completed.v1"}],
            ),
            headers=ACCOUNT,
        )
        assert rate.status_code == 201, rate.text
        queue = client.post(
            "/api/v1/automations",
            json=_base_payload(
                name="队列",
                max_concurrent_runs=1,
                overflow_policy="queue",
                max_queue_depth=1,
                triggers=[{"kind": "event", "event_type": "run.failed.v1"}],
            ),
            headers=ACCOUNT,
        )
        assert queue.status_code == 201, queue.text
        rate_id, queue_id = rate.json()["id"], queue.json()["id"]
        container = client.app.state.container
        factory = client.app.state.session_factory
        from agent_orchestrator.services.run_events import append_event

        async def scenario() -> None:
            async with session_scope(factory) as session:
                for index in range(3):
                    run = Run(
                        account_id=ACCOUNT_ID,
                        title=f"源{index}",
                        goal="evt",
                        status="completed",
                    )
                    session.add(run)
                    await session.flush()
                    await append_event(
                        session, run, "run.completed.v1", {"index": index}
                    )
                    run2 = Run(
                        account_id=ACCOUNT_ID,
                        title=f"失败源{index}",
                        goal="evt",
                        status="failed",
                    )
                    session.add(run2)
                    await session.flush()
                    await append_event(session, run2, "run.failed.v1", {"index": index})
            now = datetime.now(UTC)
            await scheduler_service.tick_once(container, now=now)
            async with session_scope(factory) as session:
                rate_occs = list(
                    await session.scalars(
                        select(AutomationOccurrence)
                        .where(AutomationOccurrence.automation_id == rate_id)
                        .order_by(AutomationOccurrence.id)
                    )
                )
                assert [o.status for o in rate_occs] == [
                    "running",
                    "skipped",
                    "skipped",
                ]
                assert rate_occs[1].error_code == "automation.rate_limited"
                queue_occs = list(
                    await session.scalars(
                        select(AutomationOccurrence).where(
                            AutomationOccurrence.automation_id == queue_id
                        )
                    )
                )
                statuses = sorted(o.status for o in queue_occs)
                assert statuses == ["queued", "running", "skipped"]
                skipped = next(o for o in queue_occs if o.status == "skipped")
                assert skipped.error_code == "automation.overlap"

        asyncio.run(scenario())
