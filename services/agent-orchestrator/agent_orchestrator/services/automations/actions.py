"""自动化操作面:暂停/恢复/归档/手动运行/触发记录/预览/run 配置快照。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from common.errors import AppError, ConflictError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_orchestrator.core.config import Settings
from agent_orchestrator.models.automation import (
    AUTOMATION_ACTIVE,
    AUTOMATION_DONE,
    AUTOMATION_PAUSED,
    PAUSED_NEEDS_ATTENTION,
    PAUSED_USER,
    TRIGGER_CRON,
    Automation,
)
from agent_orchestrator.models.runs import Run
from agent_orchestrator.repositories import (
    AutomationOccurrenceRepository,
    AutomationRepository,
    AutomationTriggerRepository,
)
from agent_orchestrator.schemas.automations import (
    AutomationRead,
    OccurrencePage,
    PreviewRequest,
    PreviewResponse,
)
from agent_orchestrator.services import pagination
from agent_orchestrator.services.automations.manage_common import (
    _ATTENTION_STATUSES,
    _read_automation,
    _to_occurrence_read,
    require_enabled,
)
from agent_orchestrator.services.automations.schedule import (
    as_utc,
    next_fire,
    preview_cron,
    validate_cron,
    validate_once,
)
from agent_orchestrator.services.automations.templates import (
    build_context,
    render_template,
)


async def pause_automation(
    session: AsyncSession,
    account_id: str,
    automation_id: str,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> AutomationRead:
    require_enabled(settings)
    automation = await AutomationRepository(session).require_visible(
        account_id, automation_id
    )
    if automation.status != AUTOMATION_DONE:
        automation.status = AUTOMATION_PAUSED
        automation.paused_reason = PAUSED_USER
        await AutomationOccurrenceRepository(session).cancel_undispatched(
            account_id, automation_id, now=now or datetime.now(UTC)
        )
        await session.flush()
    return await _read_automation(session, automation)


async def resume_automation(
    session: AsyncSession,
    account_id: str,
    automation_id: str,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> AutomationRead:
    require_enabled(settings)
    automation = await AutomationRepository(session).require_visible(
        account_id, automation_id
    )
    if automation.status == AUTOMATION_DONE:
        raise ConflictError("automation.not_active", "自动化已完成")
    if automation.paused_reason == PAUSED_NEEDS_ATTENTION:
        running = await AutomationOccurrenceRepository(session).list_running()
        for occurrence in running:
            if (
                occurrence.automation_id == automation.id
                and occurrence.account_id == automation.account_id
                and occurrence.run_id
            ):
                run = await session.get(Run, occurrence.run_id)
                if run is not None and run.status in _ATTENTION_STATUSES:
                    raise ConflictError(
                        "automation.needs_attention",
                        "关联任务仍在等待人工处理",
                        details={"run_id": run.id},
                    )
    moment = now or datetime.now(UTC)
    automation.status = AUTOMATION_ACTIVE
    automation.paused_reason = None
    automation.consecutive_failures = 0
    automation.backoff_until = None
    trigger_repo = AutomationTriggerRepository(session)
    for trigger in await trigger_repo.list_for_automation(account_id, automation.id):
        if not trigger.enabled:
            continue
        if trigger.kind == TRIGGER_CRON and (
            trigger.next_run_at is None or as_utc(trigger.next_run_at) <= moment
        ):
            trigger.next_run_at = next_fire(
                trigger.cron_expr or "", trigger.timezone, moment
            )
    await session.flush()
    return await _read_automation(session, automation)


async def archive_automation(
    session: AsyncSession,
    account_id: str,
    automation_id: str,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> None:
    require_enabled(settings)
    automation = await AutomationRepository(session).require_visible(
        account_id, automation_id
    )
    moment = now or datetime.now(UTC)
    automation.archived_at = moment
    automation.status = AUTOMATION_PAUSED
    automation.paused_reason = PAUSED_USER
    trigger_repo = AutomationTriggerRepository(session)
    for trigger in await trigger_repo.list_for_automation(account_id, automation.id):
        trigger.enabled = False
        trigger.next_run_at = None
    await AutomationOccurrenceRepository(session).cancel_undispatched(
        account_id, automation_id, now=moment
    )
    await session.flush()


def _automation_run_config(automation: Automation) -> dict[str, Any]:
    return {
        "skill_id": automation.skill_id,
        "model": automation.model,
        "workspace_id": automation.workspace_id,
        "repo_ref": automation.repo_ref,
        "mcp_server_ids": list(automation.mcp_server_ids or []),
        "connector_providers": list(automation.connector_providers or []),
        "timeout_seconds": automation.timeout_seconds,
        "token_budget": automation.token_budget,
        "cost_budget_usd": automation.cost_budget_usd,
        "auto_approve_plan": bool(automation.auto_approve_plan),
        "_title_template": automation.title_template,
        "_goal_template": automation.goal_template,
        "_automation_name": automation.name,
    }


async def run_now(
    session: AsyncSession,
    account_id: str,
    automation_id: str,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> dict[str, str]:
    require_enabled(settings)
    automation = await AutomationRepository(session).require_visible(
        account_id, automation_id
    )
    if automation.status != AUTOMATION_ACTIVE:
        raise ConflictError("automation.not_active", "自动化当前未启用")
    moment = now or datetime.now(UTC)
    occurrence_id = uuid4().hex
    context = build_context(
        automation_name=automation.name,
        trigger_id=None,
        trigger_kind="manual",
        occurrence_id=occurrence_id,
        source="manual",
        payload={},
    )
    title = render_template(automation.title_template, context)[:200]
    goal = render_template(automation.goal_template, context)
    await AutomationOccurrenceRepository(session).insert_if_absent(
        account_id=account_id,
        values={
            "id": occurrence_id,
            "automation_id": automation.id,
            "trigger_id": None,
            "trigger_source": "manual",
            "dedupe_key": f"manual:{uuid4().hex}",
            "scheduled_for": None,
            "title": title or automation.name,
            "goal": goal,
            "run_config": {
                **_automation_run_config(automation),
                "_trigger_kind": "manual",
            },
            "source_event_ids": [],
            "depth": 0,
            "status": "pending",
            "created_at": moment,
            "updated_at": moment,
        },
    )
    return {"occurrence_id": occurrence_id, "status": "pending"}


async def list_occurrences(
    session: AsyncSession,
    account_id: str,
    automation_id: str,
    *,
    limit: int = 50,
    cursor: str | None = None,
) -> OccurrencePage:
    await AutomationRepository(session).require_visible(account_id, automation_id)
    repo = AutomationOccurrenceRepository(session)
    before: tuple[datetime, str] | None = None
    if cursor:
        anchor_id = pagination.decode_cursor(
            cursor, error_code="automation.bad_cursor", message="分页游标无效"
        )
        anchor = await repo.get_for_account(account_id, anchor_id)
        if anchor is None or anchor.automation_id != automation_id:
            return OccurrencePage(items=[], next_cursor=None)
        before = (anchor.created_at, anchor.id)
    rows = await repo.list_recent(
        account_id, automation_id, limit=limit + 1, before=before
    )
    has_more = len(rows) > limit
    page = rows[:limit]
    return OccurrencePage(
        items=[_to_occurrence_read(row) for row in page],
        next_cursor=pagination.encode_cursor(page[-1].id)
        if has_more and page
        else None,
    )


def preview_trigger(
    payload: PreviewRequest, *, now: datetime | None = None
) -> PreviewResponse:
    moment = now or datetime.now(UTC)
    if payload.kind == "cron":
        if not (payload.cron_expr or "").strip():
            raise AppError("automation.invalid_schedule", "cron 触发器需要 cron_expr")
        tz_name = (payload.timezone or "UTC").strip() or "UTC"
        validate_cron(payload.cron_expr or "", tz_name)
        return PreviewResponse(
            next_runs=preview_cron(payload.cron_expr or "", tz_name, moment, 5)
        )
    if payload.kind == "once":
        return PreviewResponse(next_runs=[validate_once(payload.run_at)])
    return PreviewResponse(next_runs=[])
