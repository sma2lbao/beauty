"""自动化生命周期小工具:失败计数、退避、自动暂停与通知。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from agent_orchestrator.core.config import Settings
from agent_orchestrator.models.automation import (
    AUTOMATION_PAUSED,
    Automation,
    AutomationOccurrence,
)
from agent_orchestrator.repositories import AutomationOccurrenceRepository
from agent_orchestrator.services.automations.notify import notify_paused


def compute_backoff(settings: Settings, failures: int, now: datetime) -> datetime:
    exponent = max(0, failures - 1)
    seconds = settings.automation_failure_backoff_base_seconds * (2**exponent)
    seconds = min(seconds, settings.automation_failure_backoff_max_seconds)
    return now + timedelta(seconds=seconds)


async def pause_with_reason(
    session: AsyncSession,
    automation: Automation,
    occurrence: AutomationOccurrence | None,
    reason: str,
    *,
    error_code: str | None = None,
    now: datetime | None = None,
) -> None:
    """暂停自动化、取消未派发 occurrence 并发通知(幂等)。"""
    moment = now or datetime.now(UTC)
    automation.status = AUTOMATION_PAUSED
    automation.paused_reason = reason
    await AutomationOccurrenceRepository(session).cancel_undispatched(
        automation.account_id,
        automation.id,
        error_code=error_code or "automation.not_active",
        now=moment,
    )
    await notify_paused(session, automation, occurrence, reason, now=moment)
    await session.flush()


async def record_failure(
    session: AsyncSession,
    settings: Settings,
    automation: Automation,
    occurrence: AutomationOccurrence | None,
    *,
    error_code: str,
    error_message: str,
    now: datetime,
    pause_now: bool = False,
) -> None:
    """记一次失败并按阈值自动暂停;pause_now 用于配置性/配额类不可自愈错误。"""
    automation.consecutive_failures = int(automation.consecutive_failures or 0) + 1
    if (
        pause_now
        or automation.consecutive_failures
        >= settings.automation_max_consecutive_failures
    ):
        await pause_with_reason(
            session,
            automation,
            occurrence,
            "failures",
            error_code=error_code,
            now=now,
        )
        return
    automation.backoff_until = compute_backoff(
        settings, automation.consecutive_failures, now
    )
    await session.flush()
