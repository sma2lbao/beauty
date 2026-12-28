"""自动化管理共享:开关校验、策略/触发器校验与 DTO 转换。"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime
from typing import Any
from uuid import uuid4

from common.errors import AppError, ConflictError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_orchestrator.core.config import Settings
from agent_orchestrator.models.automation import (
    TRIGGER_API,
    TRIGGER_CRON,
    TRIGGER_EVENT,
    TRIGGER_ONCE,
    Automation,
    AutomationOccurrence,
    AutomationTrigger,
)
from agent_orchestrator.repositories import (
    AutomationOccurrenceRepository,
    AutomationTriggerRepository,
)
from agent_orchestrator.schemas.automations import (
    AutomationRead,
    OccurrenceRead,
    TriggerCreate,
    TriggerRead,
)
from agent_orchestrator.services.automations.events import (
    validate_event_filter,
    validate_event_type,
)
from agent_orchestrator.services.automations.schedule import (
    as_utc,
    next_fire,
    validate_cron,
    validate_once,
)

_API_TOKEN_PREFIX = "atr_"
_ATTENTION_STATUSES = {"awaiting_approval", "awaiting_confirmation", "awaiting_input"}


def require_enabled(settings: Settings) -> None:
    if not settings.automations_enabled:
        raise ConflictError("automation.disabled", "自动化任务未启用")


def _new_api_token() -> tuple[str, str, str]:
    token = _API_TOKEN_PREFIX + secrets.token_urlsafe(24)
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return token, digest, token[:12]


def _validate_channels(channels: list[str]) -> list[str]:
    if not channels or set(channels) != {"in_app"} or len(channels) != 1:
        raise AppError("automation.invalid_trigger", "notify_channels 仅支持 in_app")
    return ["in_app"]


def _validate_policies(
    *,
    max_queue_depth: int,
    overflow_policy: str,
    token_budget: int,
    rate_limit_max: int,
    rate_limit_window: int,
    timeout_seconds: int | None,
    cost_budget_usd: float | None,
) -> None:
    if overflow_policy == "queue" and max_queue_depth <= 0:
        raise AppError(
            "automation.invalid_trigger",
            "overflow_policy=queue 需要 max_queue_depth > 0",
        )
    if token_budget < 1000 or token_budget > 10_000_000:
        raise AppError("automation.invalid_trigger", "token_budget 超出范围")
    if rate_limit_max < 1 or rate_limit_window < 60:
        raise AppError("automation.invalid_trigger", "rate limit 配置非法")
    if timeout_seconds is not None and (
        timeout_seconds < 0 or timeout_seconds > 604800
    ):
        raise AppError("automation.invalid_trigger", "timeout_seconds 超出范围")
    if cost_budget_usd is not None and cost_budget_usd <= 0:
        raise AppError("automation.invalid_trigger", "cost_budget_usd 必须为正数")


def _validate_trigger_fields(
    *,
    kind: str,
    cron_expr: str | None,
    timezone: str | None,
    run_at: datetime | None,
    event_type: str | None,
    event_filter: dict[str, Any] | None,
    misfire_policy: str,
    coalesce_window_seconds: int,
    now: datetime,
) -> dict[str, Any]:
    """归一化触发器字段并计算 next_run_at;kind 与字段不匹配直接 400。"""
    if misfire_policy not in ("skip", "fire_once"):
        raise AppError("automation.invalid_trigger", "misfire_policy 非法")
    if kind == TRIGGER_CRON:
        if run_at is not None or event_type or (event_filter or {}):
            raise AppError("automation.invalid_trigger", "cron 触发器不接受事件字段")
        if not (cron_expr or "").strip():
            raise AppError("automation.invalid_schedule", "cron 触发器需要 cron_expr")
        tz_name = (timezone or "UTC").strip() or "UTC"
        validate_cron(cron_expr or "", tz_name)
        return {
            "cron_expr": (cron_expr or "").strip(),
            "timezone": tz_name,
            "run_at": None,
            "event_type": None,
            "event_filter": {},
            "misfire_policy": misfire_policy,
            "coalesce_window_seconds": 0,
            "next_run_at": next_fire(cron_expr or "", tz_name, now),
        }
    if kind == TRIGGER_ONCE:
        if cron_expr or timezone or event_type or (event_filter or {}):
            raise AppError(
                "automation.invalid_trigger", "once 触发器不接受 cron/事件字段"
            )
        moment = validate_once(run_at)
        return {
            "cron_expr": None,
            "timezone": None,
            "run_at": moment,
            "event_type": None,
            "event_filter": {},
            "misfire_policy": misfire_policy,
            "coalesce_window_seconds": 0,
            "next_run_at": moment,
        }
    if kind == TRIGGER_EVENT:
        if cron_expr or run_at is not None or timezone:
            raise AppError("automation.invalid_trigger", "event 触发器不接受时间字段")
        event_type_value = validate_event_type(event_type)
        return {
            "cron_expr": None,
            "timezone": None,
            "run_at": None,
            "event_type": event_type_value,
            "event_filter": validate_event_filter(event_filter or {}),
            "misfire_policy": "skip",
            "coalesce_window_seconds": coalesce_window_seconds,
            "next_run_at": None,
        }
    if kind == TRIGGER_API:
        if (
            event_type
            or cron_expr
            or timezone
            or run_at is not None
            or (event_filter or {})
        ):
            raise AppError(
                "automation.invalid_trigger", "api 触发器不接受时间/事件字段"
            )
        return {
            "cron_expr": None,
            "timezone": None,
            "run_at": None,
            "event_type": None,
            "event_filter": {},
            "misfire_policy": "skip",
            "coalesce_window_seconds": 0,
            "next_run_at": None,
        }
    raise AppError("automation.invalid_trigger", f"不支持的触发器类型:{kind}")


def _build_trigger(
    *,
    account_id: str,
    automation_id: str,
    payload: TriggerCreate,
    settings: Settings,
    now: datetime,
) -> tuple[AutomationTrigger, str | None]:
    fields = _validate_trigger_fields(
        kind=payload.kind,
        cron_expr=payload.cron_expr,
        timezone=payload.timezone,
        run_at=payload.run_at,
        event_type=payload.event_type,
        event_filter=payload.event_filter,
        misfire_policy=payload.misfire_policy,
        coalesce_window_seconds=payload.coalesce_window_seconds,
        now=now,
    )
    token = None
    token_hash = None
    token_prefix = None
    token_created_at = None
    if payload.kind == TRIGGER_API:
        token, token_hash, token_prefix = _new_api_token()
        token_created_at = now
    trigger = AutomationTrigger(
        id=uuid4().hex,
        account_id=account_id,
        automation_id=automation_id,
        kind=payload.kind,
        enabled=bool(payload.enabled),
        token_hash=token_hash,
        token_prefix=token_prefix,
        token_created_at=token_created_at,
        **fields,
    )
    return trigger, token


def _to_trigger_read(row: AutomationTrigger) -> TriggerRead:
    return TriggerRead(
        id=row.id,
        automation_id=row.automation_id,
        kind=row.kind,
        enabled=bool(row.enabled),
        cron_expr=row.cron_expr,
        timezone=row.timezone,
        run_at=row.run_at,
        event_type=row.event_type,
        event_filter=row.event_filter or {},
        misfire_policy=row.misfire_policy,
        coalesce_window_seconds=int(row.coalesce_window_seconds or 0),
        token_prefix=row.token_prefix,
        has_token=row.token_hash is not None,
        next_run_at=row.next_run_at,
        token_last_used_at=row.token_last_used_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_occurrence_read(row: AutomationOccurrence) -> OccurrenceRead:
    return OccurrenceRead(
        id=row.id,
        automation_id=row.automation_id,
        trigger_id=row.trigger_id,
        trigger_source=row.trigger_source,
        scheduled_for=row.scheduled_for,
        title=row.title,
        goal=row.goal,
        status=row.status,
        run_id=row.run_id,
        depth=int(row.depth or 0),
        attempts=int(row.attempts or 0),
        error_code=row.error_code,
        error_message=row.error_message,
        queued_at=row.queued_at,
        dispatched_at=row.dispatched_at,
        finished_at=row.finished_at,
        created_at=row.created_at,
    )


def _to_automation_read(
    row: Automation,
    triggers: list[AutomationTrigger],
    latest: AutomationOccurrence | None,
) -> AutomationRead:
    enabled_triggers = [t for t in triggers if t.enabled]
    next_run = min(
        (t.next_run_at for t in enabled_triggers if t.next_run_at is not None),
        default=None,
        key=lambda value: as_utc(value),
    )
    return AutomationRead(
        id=row.id,
        name=row.name,
        description=row.description or "",
        status=row.status,
        paused_reason=row.paused_reason,
        title_template=row.title_template,
        goal_template=row.goal_template,
        triggers=[_to_trigger_read(t) for t in triggers],
        skill_id=row.skill_id,
        model=row.model,
        workspace_id=row.workspace_id,
        repo_ref=row.repo_ref,
        mcp_server_ids=list(row.mcp_server_ids or []),
        connector_providers=list(row.connector_providers or []),
        timeout_seconds=row.timeout_seconds,
        token_budget=row.token_budget,
        cost_budget_usd=row.cost_budget_usd,
        max_concurrent_runs=int(row.max_concurrent_runs or 1),
        max_queue_depth=int(row.max_queue_depth or 0),
        overflow_policy=row.overflow_policy or "skip",
        rate_limit_max_invocations=int(row.rate_limit_max_invocations or 50),
        rate_limit_window_seconds=int(row.rate_limit_window_seconds or 3600),
        auto_approve_plan=bool(row.auto_approve_plan),
        notify_channels=list(row.notify_channels or ["in_app"]),
        consecutive_failures=int(row.consecutive_failures or 0),
        backoff_until=row.backoff_until,
        next_run_at=next_run,
        last_triggered_at=row.last_triggered_at,
        latest_occurrence=_to_occurrence_read(latest) if latest else None,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


async def _read_automation(
    session: AsyncSession, automation: Automation
) -> AutomationRead:
    triggers = await AutomationTriggerRepository(session).list_for_automation(
        automation.account_id, automation.id
    )
    latest = await AutomationOccurrenceRepository(session).latest_for(automation.id)
    return _to_automation_read(automation, triggers, latest)
