"""自动化管理面:CRUD、触发器生命周期、暂停/恢复/手动触发/预览。"""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from common.errors import AppError, ConflictError, QuotaExceededError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_orchestrator.core.config import Settings
from agent_orchestrator.models.automation import (
    AUTOMATION_ACTIVE,
    AUTOMATION_DONE,
    AUTOMATION_PAUSED,
    PAUSED_NEEDS_ATTENTION,
    PAUSED_USER,
    TRIGGER_API,
    TRIGGER_CRON,
    TRIGGER_EVENT,
    TRIGGER_ONCE,
    Automation,
    AutomationOccurrence,
    AutomationTrigger,
)
from agent_orchestrator.models.runs import Run
from agent_orchestrator.repositories import (
    AutomationOccurrenceRepository,
    AutomationRepository,
    AutomationTriggerRepository,
)
from agent_orchestrator.schemas.automations import (
    AutomationCreate,
    AutomationCreated,
    AutomationPage,
    AutomationRead,
    AutomationUpdate,
    OccurrencePage,
    OccurrenceRead,
    PreviewRequest,
    PreviewResponse,
    TriggerCreate,
    TriggerRead,
    TriggerSecretRead,
    TriggerUpdate,
)
from agent_orchestrator.services import pagination
from agent_orchestrator.services.automations.events import (
    validate_event_filter,
    validate_event_type,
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
    validate_template,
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


async def create_automation(
    session: AsyncSession,
    account_id: str,
    payload: AutomationCreate,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> AutomationCreated:
    require_enabled(settings)
    moment = now or datetime.now(UTC)
    validate_template(payload.title_template)
    validate_template(payload.goal_template)
    channels = _validate_channels(payload.notify_channels)
    if len(payload.triggers) > settings.automation_max_triggers_per_automation:
        raise AppError(
            "automation.trigger_limit_exceeded",
            f"每条自动化最多 {settings.automation_max_triggers_per_automation} "
            "个触发器",
        )
    repo = AutomationRepository(session)
    if (
        await repo.count_live_for_account(account_id)
        >= settings.automation_max_per_account
    ):
        raise QuotaExceededError(
            "automation.limit_exceeded",
            "自动化数量已达上限",
            details={"limit": settings.automation_max_per_account},
        )
    token_budget = payload.token_budget or settings.automation_default_token_budget
    max_concurrent = (
        payload.max_concurrent_runs or settings.automation_max_concurrent_runs_default
    )
    rate_max = (
        payload.rate_limit_max_invocations or settings.automation_default_rate_limit_max
    )
    rate_window = (
        payload.rate_limit_window_seconds
        or settings.automation_default_rate_limit_window_seconds
    )
    _validate_policies(
        max_queue_depth=payload.max_queue_depth,
        overflow_policy=payload.overflow_policy,
        token_budget=token_budget,
        rate_limit_max=rate_max,
        rate_limit_window=rate_window,
        timeout_seconds=payload.timeout_seconds,
        cost_budget_usd=payload.cost_budget_usd,
    )
    automation = Automation(
        account_id=account_id,
        name=payload.name.strip(),
        description=payload.description,
        status=AUTOMATION_ACTIVE,
        title_template=payload.title_template,
        goal_template=payload.goal_template,
        skill_id=payload.skill_id,
        model=payload.model,
        workspace_id=payload.workspace_id,
        repo_ref=payload.repo_ref.model_dump() if payload.repo_ref else None,
        mcp_server_ids=list(payload.mcp_server_ids),
        connector_providers=list(payload.connector_providers),
        timeout_seconds=payload.timeout_seconds,
        token_budget=token_budget,
        cost_budget_usd=payload.cost_budget_usd,
        max_concurrent_runs=max_concurrent,
        max_queue_depth=payload.max_queue_depth,
        overflow_policy=payload.overflow_policy,
        rate_limit_max_invocations=rate_max,
        rate_limit_window_seconds=rate_window,
        auto_approve_plan=payload.auto_approve_plan,
        notify_channels=channels,
    )
    await repo.add(automation)
    tokens: dict[str, str] = {}
    trigger_repo = AutomationTriggerRepository(session)
    for item in payload.triggers:
        trigger, token = _build_trigger(
            account_id=account_id,
            automation_id=automation.id,
            payload=item,
            settings=settings,
            now=moment,
        )
        await trigger_repo.add(trigger)
        if token:
            tokens[trigger.id] = token
    read = await _read_automation(session, automation)
    return AutomationCreated(**read.model_dump(), trigger_tokens=tokens)


async def list_automations(
    session: AsyncSession,
    account_id: str,
    *,
    limit: int = 50,
    cursor: str | None = None,
    status: str | None = None,
) -> AutomationPage:
    repo = AutomationRepository(session)
    before: tuple[datetime, str] | None = None
    if cursor:
        anchor_id = pagination.decode_cursor(
            cursor, error_code="automation.bad_cursor", message="分页游标无效"
        )
        anchor = await repo.get_for_account(account_id, anchor_id)
        if anchor is None:
            return AutomationPage(items=[], next_cursor=None)
        before = (anchor.created_at, anchor.id)
    rows = await repo.list_recent(
        account_id, limit=limit + 1, status=status, before=before
    )
    has_more = len(rows) > limit
    page = rows[:limit]
    trigger_repo = AutomationTriggerRepository(session)
    occurrence_repo = AutomationOccurrenceRepository(session)
    items = []
    for row in page:
        triggers = await trigger_repo.list_for_automation(account_id, row.id)
        latest = await occurrence_repo.latest_for(row.id)
        items.append(_to_automation_read(row, triggers, latest))
    return AutomationPage(
        items=items,
        next_cursor=pagination.encode_cursor(page[-1].id)
        if has_more and page
        else None,
    )


async def get_automation(
    session: AsyncSession, account_id: str, automation_id: str
) -> AutomationRead:
    row = await AutomationRepository(session).require_visible(account_id, automation_id)
    return await _read_automation(session, row)


async def update_automation(
    session: AsyncSession,
    account_id: str,
    automation_id: str,
    payload: AutomationUpdate,
    settings: Settings,
) -> AutomationRead:
    require_enabled(settings)
    row = await AutomationRepository(session).require_visible(account_id, automation_id)
    data = payload.model_dump(exclude_unset=True)
    if "title_template" in data and data["title_template"] is not None:
        validate_template(data["title_template"])
    if "goal_template" in data and data["goal_template"] is not None:
        validate_template(data["goal_template"])
    if "notify_channels" in data and data["notify_channels"] is not None:
        data["notify_channels"] = _validate_channels(data["notify_channels"])
    if "name" in data and data["name"] is not None:
        data["name"] = data["name"].strip()
    if "repo_ref" in data and data["repo_ref"] is not None:
        data["repo_ref"] = payload.repo_ref.model_dump() if payload.repo_ref else None
    token_budget = data.get("token_budget") or row.token_budget
    max_queue_depth = (
        data["max_queue_depth"]
        if "max_queue_depth" in data and data["max_queue_depth"] is not None
        else int(row.max_queue_depth or 0)
    )
    overflow_policy = (
        data["overflow_policy"]
        if "overflow_policy" in data and data["overflow_policy"] is not None
        else row.overflow_policy
    )
    rate_max = (
        data["rate_limit_max_invocations"]
        if "rate_limit_max_invocations" in data
        and data["rate_limit_max_invocations"] is not None
        else int(row.rate_limit_max_invocations)
    )
    rate_window = (
        data["rate_limit_window_seconds"]
        if "rate_limit_window_seconds" in data
        and data["rate_limit_window_seconds"] is not None
        else int(row.rate_limit_window_seconds)
    )
    timeout_seconds = data.get("timeout_seconds", row.timeout_seconds)
    cost_budget = data.get("cost_budget_usd", row.cost_budget_usd)
    _validate_policies(
        max_queue_depth=max_queue_depth,
        overflow_policy=overflow_policy,
        token_budget=token_budget,
        rate_limit_max=rate_max,
        rate_limit_window=rate_window,
        timeout_seconds=timeout_seconds,
        cost_budget_usd=cost_budget,
    )
    for key, value in data.items():
        if key == "repo_ref" and value is None and payload.repo_ref is None:
            setattr(row, key, None)
        elif value is None and key not in {
            "skill_id",
            "model",
            "workspace_id",
            "repo_ref",
            "timeout_seconds",
            "cost_budget_usd",
        }:
            continue
        else:
            setattr(row, key, value)
    await session.flush()
    return await _read_automation(session, row)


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
