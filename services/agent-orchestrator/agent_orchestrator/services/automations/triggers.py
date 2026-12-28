"""自动化触发器生命周期:新增/更新/删除/token 轮换。"""

from __future__ import annotations

from datetime import UTC, datetime

from common.errors import AppError, ConflictError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_orchestrator.core.config import Settings
from agent_orchestrator.models.automation import (
    AUTOMATION_DONE,
    TRIGGER_API,
    TRIGGER_CRON,
    TRIGGER_ONCE,
)
from agent_orchestrator.repositories import (
    AutomationOccurrenceRepository,
    AutomationRepository,
    AutomationTriggerRepository,
)
from agent_orchestrator.schemas.automations import (
    TriggerCreate,
    TriggerRead,
    TriggerSecretRead,
    TriggerUpdate,
)
from agent_orchestrator.services.automations.manage_common import (
    _build_trigger,
    _new_api_token,
    _to_trigger_read,
    _validate_trigger_fields,
    require_enabled,
)


async def add_trigger(
    session: AsyncSession,
    account_id: str,
    automation_id: str,
    payload: TriggerCreate,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> tuple[TriggerRead | TriggerSecretRead, str | None]:
    require_enabled(settings)
    automation = await AutomationRepository(session).require_visible(
        account_id, automation_id
    )
    if automation.status == AUTOMATION_DONE:
        raise ConflictError("automation.not_active", "自动化已完成,请新建自动化")
    trigger_repo = AutomationTriggerRepository(session)
    count = await trigger_repo.count_for_automation(automation_id)
    if count >= settings.automation_max_triggers_per_automation:
        raise AppError(
            "automation.trigger_limit_exceeded",
            f"每条自动化最多 {settings.automation_max_triggers_per_automation} "
            "个触发器",
        )
    trigger, token = _build_trigger(
        account_id=account_id,
        automation_id=automation_id,
        payload=payload,
        settings=settings,
        now=now or datetime.now(UTC),
    )
    await trigger_repo.add(trigger)
    if token:
        return (
            TriggerSecretRead(**_to_trigger_read(trigger).model_dump(), token=token),
            token,
        )
    return _to_trigger_read(trigger), None


async def update_trigger(
    session: AsyncSession,
    account_id: str,
    automation_id: str,
    trigger_id: str,
    payload: TriggerUpdate,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> TriggerRead:
    require_enabled(settings)
    automation = await AutomationRepository(session).require_visible(
        account_id, automation_id
    )
    if automation.status == AUTOMATION_DONE:
        raise ConflictError("automation.not_active", "自动化已完成,请新建自动化")
    trigger_repo = AutomationTriggerRepository(session)
    trigger = await trigger_repo.require_for_automation(
        account_id, automation_id, trigger_id
    )
    data = payload.model_dump(exclude_unset=True)
    moment = now or datetime.now(UTC)
    kind = trigger.kind
    fields = _validate_trigger_fields(
        kind=kind,
        cron_expr=data.get("cron_expr", trigger.cron_expr),
        timezone=data.get("timezone", trigger.timezone),
        run_at=data.get("run_at", trigger.run_at),
        event_type=data.get("event_type", trigger.event_type),
        event_filter=data.get("event_filter", trigger.event_filter),
        misfire_policy=data.get("misfire_policy", trigger.misfire_policy),
        coalesce_window_seconds=data.get(
            "coalesce_window_seconds", int(trigger.coalesce_window_seconds or 0)
        ),
        now=moment,
    )
    schedule_changed = any(key in data for key in ("cron_expr", "timezone", "run_at"))
    was_enabled = bool(trigger.enabled)
    enabled = data.get("enabled", was_enabled)
    if not enabled:
        fields["next_run_at"] = None
    elif kind in (TRIGGER_CRON, TRIGGER_ONCE) and (
        schedule_changed or not was_enabled or trigger.next_run_at is None
    ):
        # 已重新计算 next_run_at;保留上面 validate 的结果
        pass
    elif kind in (TRIGGER_CRON, TRIGGER_ONCE) and not schedule_changed:
        fields["next_run_at"] = trigger.next_run_at
    for key, value in fields.items():
        setattr(trigger, key, value)
    trigger.enabled = bool(enabled)
    if not enabled:
        await AutomationOccurrenceRepository(session).cancel_undispatched(
            account_id, automation_id, trigger_id=trigger_id, now=moment
        )
    await session.flush()
    return _to_trigger_read(trigger)


async def delete_trigger(
    session: AsyncSession,
    account_id: str,
    automation_id: str,
    trigger_id: str,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> None:
    require_enabled(settings)
    await AutomationRepository(session).require_visible(account_id, automation_id)
    trigger_repo = AutomationTriggerRepository(session)
    trigger = await trigger_repo.require_for_automation(
        account_id, automation_id, trigger_id
    )
    if await trigger_repo.count_for_automation(automation_id) <= 1:
        raise AppError("automation.invalid_trigger", "至少保留一个触发器")
    moment = now or datetime.now(UTC)
    trigger.deleted_at = moment
    trigger.enabled = False
    trigger.next_run_at = None
    await AutomationOccurrenceRepository(session).cancel_undispatched(
        account_id, automation_id, trigger_id=trigger_id, now=moment
    )
    await session.flush()


async def rotate_trigger_token(
    session: AsyncSession,
    account_id: str,
    automation_id: str,
    trigger_id: str,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> TriggerSecretRead:
    require_enabled(settings)
    await AutomationRepository(session).require_visible(account_id, automation_id)
    trigger = await AutomationTriggerRepository(session).require_for_automation(
        account_id, automation_id, trigger_id
    )
    if trigger.kind != TRIGGER_API:
        raise AppError("automation.invalid_trigger", "只有 api 触发器支持令牌")
    token, digest, prefix = _new_api_token()
    trigger.token_hash = digest
    trigger.token_prefix = prefix
    trigger.token_created_at = now or datetime.now(UTC)
    await session.flush()
    return TriggerSecretRead(**_to_trigger_read(trigger).model_dump(), token=token)
