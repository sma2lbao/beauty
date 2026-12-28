"""同步 running occurrence 与 run 终态:映射、失败退避、需人工介入暂停、通知。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from common.logging import get_logger
from database.session import session_scope
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_orchestrator.core.config import Settings
from agent_orchestrator.models.automation import (
    AUTOMATION_ACTIVE,
    OCCURRENCE_CANCELLED,
    OCCURRENCE_FAILED,
    OCCURRENCE_SUCCEEDED,
    PAUSED_NEEDS_ATTENTION,
    AutomationOccurrence,
)
from agent_orchestrator.models.runs import Run
from agent_orchestrator.repositories import (
    AutomationOccurrenceRepository,
    AutomationRepository,
)
from agent_orchestrator.services.automations.lifecycle import (
    pause_with_reason,
    record_failure,
)

logger = get_logger(__name__)

_AWAITING_HUMAN = frozenset(
    {"awaiting_confirmation", "awaiting_input", "awaiting_approval"}
)


async def _sync_one(
    session: AsyncSession,
    settings: Settings,
    occurrence: AutomationOccurrence,
    now: datetime,
) -> None:
    if not occurrence.run_id:
        return
    run = await session.get(Run, occurrence.run_id)
    if run is None or run.account_id != occurrence.account_id:
        occurrence.status = OCCURRENCE_FAILED
        occurrence.error_code = "automation.run_missing"
        occurrence.error_message = "关联 run 不存在"
        occurrence.finished_at = now
        await session.flush()
        return
    automation = await AutomationRepository(session).get_for_account(
        occurrence.account_id, occurrence.automation_id
    )
    if automation is None:
        return
    status = str(run.status)
    if status == "completed":
        occurrence.status = OCCURRENCE_SUCCEEDED
        occurrence.error_code = None
        occurrence.error_message = None
        occurrence.finished_at = now
        automation.consecutive_failures = 0
        automation.backoff_until = None
        await session.flush()
        return
    if status in ("failed", "blocked"):
        occurrence.status = OCCURRENCE_FAILED
        occurrence.error_code = f"run.{status}"
        occurrence.error_message = (run.status_reason or run.title or "")[:2000]
        occurrence.finished_at = now
        await session.flush()
        await record_failure(
            session,
            settings,
            automation,
            occurrence,
            error_code=occurrence.error_code,
            error_message=occurrence.error_message,
            now=now,
        )
        return
    if status == "cancelled":
        occurrence.status = OCCURRENCE_CANCELLED
        occurrence.finished_at = now
        await session.flush()
        return
    needs_human = status in {"awaiting_confirmation", "awaiting_input"} or (
        status == "awaiting_approval" and not bool(run.auto_approve_plan)
    )
    if needs_human and automation.status == AUTOMATION_ACTIVE:
        await pause_with_reason(
            session,
            automation,
            occurrence,
            PAUSED_NEEDS_ATTENTION,
            error_code="automation.needs_attention",
            now=now,
        )


async def sync_running_once(
    factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    now: datetime | None = None,
) -> int:
    """扫一轮 running occurrence;每条独立事务,映射幂等可重复执行。"""
    moment = now or datetime.now(UTC)
    async with session_scope(factory) as session:
        rows = await AutomationOccurrenceRepository(session).list_running(
            limit=settings.automation_batch_limit
        )
        work = [(row.account_id, row.id) for row in rows]
    synced = 0
    for account_id, occurrence_id in work:
        try:
            async with session_scope(factory) as session:
                occurrence = await AutomationOccurrenceRepository(
                    session
                ).get_for_account(account_id, occurrence_id)
                if occurrence is None or occurrence.status != "running":
                    continue
                await _sync_one(session, settings, occurrence, moment)
                synced += 1
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 单条同步失败下一轮重试
            logger.warning(
                "automation occurrence sync failed",
                occurrence_id=occurrence_id,
                error=f"{type(exc).__name__}: {exc}",
            )
    return synced
