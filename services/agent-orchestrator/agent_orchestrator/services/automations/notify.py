"""自动化通知:automation.status 投影(幂等 dedupe_key,payload 带来源)。"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from agent_orchestrator.models.automation import Automation, AutomationOccurrence
from agent_orchestrator.repositories import NotificationRepository

KIND_AUTOMATION_STATUS = "automation.status"

_PAUSE_TITLES = {
    "failures": ("自动化已暂停", "连续失败达到阈值,请检查后恢复", "danger"),
    "needs_attention": (
        "自动化等待人工处理",
        "关联任务需要确认或输入,处理后请恢复自动化",
        "warning",
    ),
    "quota": ("自动化已暂停", "账号配额不足,恢复配额后可手动恢复", "warning"),
}


async def notify_paused(
    session: AsyncSession,
    automation: Automation,
    occurrence: AutomationOccurrence | None,
    reason: str,
    *,
    now: datetime | None = None,
) -> bool:
    title, body, tone = _PAUSE_TITLES.get(
        reason, ("自动化已暂停", "自动化已暂停", "warning")
    )
    dedupe = f"pause:{occurrence.id if occurrence else automation.id}:{reason}"
    return await NotificationRepository(session).insert_if_absent(
        account_id=automation.account_id,
        kind=KIND_AUTOMATION_STATUS,
        dedupe_key=dedupe,
        title=title,
        body=f"{automation.name}:{body}"[:300],
        tone=tone,
        to_path=f"/automations?automation={automation.id}",
        run_id=occurrence.run_id if occurrence else None,
        payload={
            "automation_id": automation.id,
            "trigger_id": occurrence.trigger_id if occurrence else None,
            "occurrence_id": occurrence.id if occurrence else None,
            "run_id": occurrence.run_id if occurrence else None,
            "error_code": None,
            "paused_reason": reason,
            "channels": list(automation.notify_channels or ["in_app"]),
        },
        created_at=now or datetime.now(UTC),
    )


async def notify_dispatch_failed(
    session: AsyncSession,
    automation: Automation,
    occurrence: AutomationOccurrence,
    *,
    now: datetime | None = None,
) -> bool:
    return await NotificationRepository(session).insert_if_absent(
        account_id=automation.account_id,
        kind=KIND_AUTOMATION_STATUS,
        dedupe_key=f"dispatch:{occurrence.id}",
        title="自动化触发失败",
        body=(f"{automation.name}:{occurrence.error_message or '派发失败'}")[:300],
        tone="danger",
        to_path=f"/automations?automation={automation.id}",
        run_id=occurrence.run_id,
        payload={
            "automation_id": automation.id,
            "trigger_id": occurrence.trigger_id,
            "occurrence_id": occurrence.id,
            "run_id": occurrence.run_id,
            "error_code": occurrence.error_code,
            "channels": list(automation.notify_channels or ["in_app"]),
        },
        created_at=now or datetime.now(UTC),
    )


async def notify_missed(
    session: AsyncSession,
    automation: Automation,
    occurrence: AutomationOccurrence,
    *,
    trigger_id: str,
    run_at: datetime | None,
    now: datetime | None = None,
) -> bool:
    return await NotificationRepository(session).insert_if_absent(
        account_id=automation.account_id,
        kind=KIND_AUTOMATION_STATUS,
        dedupe_key=f"missed:{trigger_id}:{run_at.isoformat() if run_at else ''}",
        title="自动化错过了一次触发",
        body=f"{automation.name}:槽位已过期,按跳过策略处理"[:300],
        tone="warning",
        to_path=f"/automations?automation={automation.id}",
        payload={
            "automation_id": automation.id,
            "trigger_id": trigger_id,
            "occurrence_id": occurrence.id,
            "error_code": "automation.missed",
            "channels": list(automation.notify_channels or ["in_app"]),
        },
        created_at=now or datetime.now(UTC),
    )
