"""自动化交互边界:校验错误、run 级预算与 plan 自动批准入队。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from agent_orchestrator.models.runs import Run
from agent_orchestrator.services import run_quota
from agent_orchestrator.services import usage as usage_service
from database.session import session_scope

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
