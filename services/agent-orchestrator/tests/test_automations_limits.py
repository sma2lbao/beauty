"""自动化限流与并发溢出队列:滚动窗口与 skip/queue 策略。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from agent_orchestrator.models.automation import AutomationOccurrence
from agent_orchestrator.models.runs import Run
from agent_orchestrator.services.automations import scheduler as scheduler_service
from database.session import session_scope
from sqlalchemy import select

from tests.conftest import ACCOUNT, FakeLLM, _client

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
