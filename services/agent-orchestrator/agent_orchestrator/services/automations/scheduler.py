"""自动化调度循环:tick 生成槽位/消费事件/解锁队列/派发/同步/清理。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from common.logging import get_logger
from database.session import session_scope
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_orchestrator.core.config import Settings
from agent_orchestrator.models.automation import (
    AUTOMATION_ACTIVE,
    AUTOMATION_DONE,
    OCCURRENCE_PENDING,
    OCCURRENCE_RUNNING,
    OCCURRENCE_SKIPPED,
    TRIGGER_CRON,
    TRIGGER_ONCE,
    Automation,
    AutomationTrigger,
)
from agent_orchestrator.repositories import (
    AutomationEventRepository,
    AutomationOccurrenceRepository,
    AutomationRepository,
    AutomationTriggerRepository,
)
from agent_orchestrator.services.automations.dispatch import dispatch_pending_once
from agent_orchestrator.services.automations.events import process_events_once
from agent_orchestrator.services.automations.manage import _automation_run_config
from agent_orchestrator.services.automations.notify import notify_missed
from agent_orchestrator.services.automations.schedule import (
    as_utc,
    latest_fire_at_or_before,
    next_fire,
)
from agent_orchestrator.services.automations.sync import sync_running_once
from agent_orchestrator.services.automations.templates import (
    build_context,
    render_template,
)

logger = get_logger(__name__)


def _iso(moment: datetime) -> str:
    return as_utc(moment).isoformat()


async def _insert_scheduled(
    session: AsyncSession,
    automation: Automation,
    trigger: AutomationTrigger,
    *,
    dedupe_key: str,
    scheduled_for: datetime,
    status: str,
    error_code: str | None,
    now: datetime,
) -> bool:
    occurrence_id = uuid4().hex
    context = build_context(
        automation_name=automation.name,
        trigger_id=trigger.id,
        trigger_kind=trigger.kind,
        occurrence_id=occurrence_id,
        scheduled_for=as_utc(scheduled_for),
        source=trigger.kind,
        payload={},
        event_count=1,
    )
    title = render_template(automation.title_template, context)[:200]
    goal = render_template(automation.goal_template, context)
    values = {
        "id": occurrence_id,
        "automation_id": automation.id,
        "trigger_id": trigger.id,
        "trigger_source": trigger.kind,
        "dedupe_key": dedupe_key,
        "scheduled_for": as_utc(scheduled_for),
        "title": title or automation.name,
        "goal": goal,
        "run_config": {
            **_automation_run_config(automation),
            "_trigger_kind": trigger.kind,
        },
        "source_event_ids": [],
        "depth": 0,
        "status": status,
        "error_code": error_code,
        "error_message": error_code,
        "finished_at": now if status == OCCURRENCE_SKIPPED else None,
    }
    occurrence, inserted = await AutomationOccurrenceRepository(
        session
    ).insert_if_absent(account_id=automation.account_id, values=values)
    if inserted and status == OCCURRENCE_SKIPPED and error_code == "automation.missed":
        await notify_missed(
            session,
            automation,
            occurrence,
            trigger_id=trigger.id,
            run_at=scheduled_for,
            now=now,
        )
    return inserted


async def _disable_once(
    session: AsyncSession, automation: Automation, trigger: AutomationTrigger
) -> None:
    trigger.enabled = False
    trigger.next_run_at = None
    await session.flush()
    remaining = await AutomationTriggerRepository(session).count_enabled_for_automation(
        automation.id
    )
    if remaining == 0:
        automation.status = AUTOMATION_DONE
        automation.paused_reason = None


async def _fire_cron(
    session: AsyncSession,
    settings: Settings,
    automation: Automation,
    trigger: AutomationTrigger,
    slot: datetime,
    now: datetime,
) -> int:
    grace = timedelta(seconds=settings.automation_misfire_grace_seconds)
    expr = trigger.cron_expr or ""
    tz_name = trigger.timezone
    created = 0
    if slot < now - grace:
        if trigger.misfire_policy == "fire_once":
            latest = latest_fire_at_or_before(expr, tz_name, now)
            inserted = await _insert_scheduled(
                session,
                automation,
                trigger,
                dedupe_key=f"schedule:{_iso(latest)}",
                scheduled_for=latest,
                status=OCCURRENCE_PENDING,
                error_code=None,
                now=now,
            )
            created += int(inserted)
            trigger.next_run_at = next_fire(expr, tz_name, now)
        else:
            inserted = await _insert_scheduled(
                session,
                automation,
                trigger,
                dedupe_key=f"misfire:{_iso(slot)}",
                scheduled_for=slot,
                status=OCCURRENCE_SKIPPED,
                error_code="automation.missed",
                now=now,
            )
            created += int(inserted)
            trigger.next_run_at = next_fire(expr, tz_name, now)
        return created
    current = slot
    for _ in range(20):
        if current > now or current < now - grace:
            break
        inserted = await _insert_scheduled(
            session,
            automation,
            trigger,
            dedupe_key=f"schedule:{_iso(current)}",
            scheduled_for=current,
            status=OCCURRENCE_PENDING,
            error_code=None,
            now=now,
        )
        created += int(inserted)
        current = next_fire(expr, tz_name, current)
    trigger.next_run_at = current
    return created


async def _fire_once(
    session: AsyncSession,
    settings: Settings,
    automation: Automation,
    trigger: AutomationTrigger,
    slot: datetime,
    now: datetime,
) -> int:
    grace = timedelta(seconds=settings.automation_misfire_grace_seconds)
    created = 0
    if slot < now - grace:
        if trigger.misfire_policy == "fire_once":
            inserted = await _insert_scheduled(
                session,
                automation,
                trigger,
                dedupe_key=f"once:{_iso(slot)}",
                scheduled_for=slot,
                status=OCCURRENCE_PENDING,
                error_code=None,
                now=now,
            )
            created += int(inserted)
        else:
            inserted = await _insert_scheduled(
                session,
                automation,
                trigger,
                dedupe_key=f"once:{_iso(slot)}",
                scheduled_for=slot,
                status=OCCURRENCE_SKIPPED,
                error_code="automation.missed",
                now=now,
            )
            created += int(inserted)
    else:
        inserted = await _insert_scheduled(
            session,
            automation,
            trigger,
            dedupe_key=f"once:{_iso(slot)}",
            scheduled_for=slot,
            status=OCCURRENCE_PENDING,
            error_code=None,
            now=now,
        )
        created += int(inserted)
    await _disable_once(session, automation, trigger)
    return created


async def _materialize_trigger(
    factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    trigger_id: str,
    now: datetime,
) -> int:
    async with session_scope(factory) as session:
        trigger = await AutomationTriggerRepository(session).get_by_id(trigger_id)
        if (
            trigger is None
            or not trigger.enabled
            or trigger.next_run_at is None
            or trigger.kind not in (TRIGGER_CRON, TRIGGER_ONCE)
        ):
            return 0
        slot = as_utc(trigger.next_run_at)
        if slot > now:
            return 0
        automation = await AutomationRepository(session).get_for_account(
            trigger.account_id, trigger.automation_id
        )
        if (
            automation is None
            or automation.archived_at is not None
            or automation.status != AUTOMATION_ACTIVE
        ):
            return 0
        if trigger.kind == TRIGGER_CRON:
            return await _fire_cron(session, settings, automation, trigger, slot, now)
        return await _fire_once(session, settings, automation, trigger, slot, now)


async def schedule_time_occurrences_once(
    factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    now: datetime | None = None,
) -> int:
    moment = now or datetime.now(UTC)
    async with session_scope(factory) as session:
        due_ids = [
            row.id
            for row in await AutomationTriggerRepository(session).list_due(
                moment, limit=settings.automation_batch_limit
            )
        ]
    total = 0
    for trigger_id in due_ids:
        try:
            total += await _materialize_trigger(factory, settings, trigger_id, moment)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 单个触发器失败不阻塞整轮
            logger.warning(
                "automation schedule materialization failed",
                trigger_id=trigger_id,
                error=f"{type(exc).__name__}: {exc}",
            )
    return total


async def promote_queued_once(
    factory: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> int:
    async with session_scope(factory) as session:
        automation_ids = [
            row.id
            for row in await AutomationRepository(session).list_active(
                limit=settings.automation_batch_limit
            )
        ]
    promoted = 0
    for automation_id in automation_ids:
        try:
            async with session_scope(factory) as session:
                automation = await session.get(Automation, automation_id)
                if (
                    automation is None
                    or automation.status != AUTOMATION_ACTIVE
                    or automation.archived_at is not None
                ):
                    continue
                repo = AutomationOccurrenceRepository(session)
                running = await repo.count_statuses(
                    automation.id, (OCCURRENCE_RUNNING,)
                )
                slots = int(automation.max_concurrent_runs or 1) - running
                if slots <= 0:
                    continue
                queued = await repo.list_queued(automation.id, limit=slots)
                promoted += await repo.promote_queued([row.id for row in queued])
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "automation queue promotion failed",
                automation_id=automation_id,
                error=f"{type(exc).__name__}: {exc}",
            )
    return promoted


async def purge_once(
    factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    now: datetime | None = None,
) -> dict[str, int]:
    moment = now or datetime.now(UTC)
    async with session_scope(factory) as session:
        occ_repo = AutomationOccurrenceRepository(session)
        event_repo = AutomationEventRepository(session)
        occurrences = await occ_repo.purge_terminal_before(
            moment - timedelta(days=settings.automation_occurrence_retention_days)
        )
        events = await event_repo.purge_processed_before(
            moment - timedelta(days=settings.automation_event_retention_days)
        )
    return {"occurrences": occurrences, "events": events}


async def tick_once(container: Any, *, now: datetime | None = None) -> dict[str, int]:
    """执行一轮完整 tick(测试可直接调用;容器调度循环用同一入口)。"""
    moment = now or datetime.now(UTC)
    settings: Settings = container.settings
    factory = container.session_factory
    assert factory is not None
    scheduled = await schedule_time_occurrences_once(factory, settings, now=moment)
    events = await process_events_once(factory, settings, now=moment)
    promoted = await promote_queued_once(factory, settings)
    dispatched = await dispatch_pending_once(container, now=moment)
    synced = await sync_running_once(factory, settings, now=moment)
    purged = await purge_once(factory, settings, now=moment)
    return {
        "scheduled": scheduled,
        "events": events,
        "promoted": promoted,
        "dispatched": dispatched,
        "synced": synced,
        "purged_occurrences": purged["occurrences"],
        "purged_events": purged["events"],
    }


async def scheduler_loop(container: Any) -> None:
    settings: Settings = container.settings
    interval = float(settings.automation_tick_interval_seconds)
    if interval <= 0 or container.session_factory is None:
        return
    while True:
        try:
            await tick_once(container)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 下一轮继续
            logger.warning(
                "automation tick failed", error=f"{type(exc).__name__}: {exc}"
            )
        await asyncio.sleep(interval)


def start_scheduler(container: Any) -> asyncio.Task[None]:
    return asyncio.create_task(
        scheduler_loop(container), name="orchestrator-automation-scheduler"
    )
