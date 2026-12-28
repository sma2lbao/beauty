"""自动化事件信封:内部 run 终态、入站 API 触发、事件匹配与防环。

所有非时间触发器都先落 automation_events(与来源同事务 / API 请求内幂等写入),
再由调度 tick 消费并派生 occurrence;下游唯一约束保证重放不产生第二个 run。
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from common.errors import AppError, ConflictError, NotFoundError, UnauthorizedError
from common.logging import get_logger
from database.session import session_scope
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_orchestrator.core.config import Settings
from agent_orchestrator.models.automation import (
    API_EVENT_TYPE,
    EVENT_SOURCE_API,
    EVENT_SOURCE_INTERNAL,
    INTERNAL_EVENT_TYPES,
    Automation,
    AutomationEvent,
    AutomationOccurrence,
    AutomationTrigger,
)
from agent_orchestrator.models.runs import Run
from agent_orchestrator.repositories import (
    AutomationEventRepository,
    AutomationOccurrenceRepository,
    AutomationRepository,
    AutomationTriggerRepository,
)
from agent_orchestrator.services.automations.templates import (
    build_context,
    render_template,
)

logger = get_logger(__name__)

_MAX_FILTER_KEYS = 8
_MAX_FILTER_STRING = 200
_MAX_IDEMPOTENCY_KEY = 128
_MAX_EVENT_IDS = 100


def validate_event_filter(value: dict[str, Any]) -> dict[str, Any]:
    """event_filter 只收最多 8 个顶层标量键值;用于 trigger 创建/更新。"""
    result: dict[str, Any] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not key or len(key) > 40:
            raise AppError("automation.invalid_event_filter", "event_filter 键非法")
        scalar = isinstance(item, (bool, int, float)) or (
            isinstance(item, str) and len(item) <= _MAX_FILTER_STRING
        )
        if scalar:
            result[key] = item
        else:
            raise AppError(
                "automation.invalid_event_filter",
                "event_filter 的值只允许标量(string/number/bool)",
            )
    if len(result) > _MAX_FILTER_KEYS:
        raise AppError(
            "automation.invalid_event_filter",
            f"event_filter 最多 {_MAX_FILTER_KEYS} 个键",
        )
    return result


def _same_scalar(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    return left == right


def event_filter_matches(event_filter: dict[str, Any], payload: dict[str, Any]) -> bool:
    for key, expected in (event_filter or {}).items():
        if key not in payload or not _same_scalar(payload[key], expected):
            return False
    return True


def validate_event_type(event_type: str | None) -> str:
    value = (event_type or "").strip()
    if value not in INTERNAL_EVENT_TYPES:
        raise AppError(
            "automation.invalid_event_type",
            f"事件类型不在白名单:{value or '(空)'}",
        )
    return value


def _api_event_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _automation_run_config(automation: Automation) -> dict[str, Any]:
    """创建 occurrence 时冻结的执行配置 + 模板(仅供 coalesce 重新渲染)。"""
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
        "auto_approve_plan": automatic_approve(automation),
        "_title_template": automation.title_template,
        "_goal_template": automation.goal_template,
        "_automation_name": automation.name,
    }


def automatic_approve(automation: Automation) -> bool:
    return bool(automation.auto_approve_plan)


def _render_occurrence(
    automation: Automation,
    trigger: AutomationTrigger,
    *,
    event: AutomationEvent | None,
    occurrence_id: str,
    event_count: int = 1,
    event_ids: list[str] | None = None,
    automation_name: str | None = None,
    title_template: str | None = None,
    goal_template: str | None = None,
) -> tuple[str, str]:
    context = build_context(
        automation_name=automation_name or automation.name,
        trigger_id=trigger.id,
        trigger_kind=trigger.kind,
        occurrence_id=occurrence_id,
        event_id=event.id if event else None,
        event_type=event.event_type if event else None,
        source=trigger.kind,
        payload=(event.payload if event else None),
        event_count=event_count,
    )
    title = render_template(title_template or automation.title_template, context)[:200]
    goal = render_template(goal_template or automation.goal_template, context)
    return title or automation.name, goal


async def record_internal_event(
    session: AsyncSession,
    *,
    account_id: str,
    run_id: str,
    event_id: str,
    event_type: str,
    payload: dict[str, Any],
) -> None:
    """run_events.append_event 调用:白名单终态事件同事务落收件表。"""
    if event_type not in INTERNAL_EVENT_TYPES:
        return
    await AutomationEventRepository(session).insert_if_absent(
        account_id=account_id,
        source=EVENT_SOURCE_INTERNAL,
        provider_event_id=event_id,
        event_type=event_type,
        payload=payload,
        source_run_id=run_id,
        event_id=event_id,
    )


async def fire_api_trigger(
    session: AsyncSession,
    settings: Settings,
    *,
    trigger_id: str,
    token: str | None,
    idempotency_key: str | None,
    payload: Any,
    now: datetime | None = None,
) -> dict[str, Any]:
    """POST /automation-triggers/{id}/fire 的业务实现(见契约 §3.5)。"""
    if not settings.automations_enabled:
        raise NotFoundError("automation.trigger_not_found", "触发器不存在")
    triggers = AutomationTriggerRepository(session)
    trigger = await triggers.get_by_id(trigger_id)
    if trigger is None or trigger.kind != "api" or trigger.token_hash is None:
        raise NotFoundError("automation.trigger_not_found", "触发器不存在")
    if not token or not hmac.compare_digest(_api_event_hash(token), trigger.token_hash):
        raise UnauthorizedError("automation.invalid_token", "触发器令牌无效")
    automation = await AutomationRepository(session).get_for_account(
        trigger.account_id, trigger.automation_id
    )
    if automation is None or automation.archived_at is not None:
        raise NotFoundError("automation.trigger_not_found", "触发器不存在")
    if not trigger.enabled or automation.status != "active":
        raise ConflictError("automation.not_active", "自动化未启用")
    key = (idempotency_key or "").strip()
    if not key or len(key) > _MAX_IDEMPOTENCY_KEY:
        raise AppError(
            "automation.idempotency_key_required",
            "需要 1..128 字符的 Idempotency-Key",
        )
    if not isinstance(payload, dict):
        raise AppError("automation.invalid_payload", "请求体必须是 JSON object")
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(raw.encode("utf-8")) > settings.automation_event_payload_max_bytes:
        raise AppError("automation.invalid_payload", "事件 payload 超过大小上限")
    provider_event_id = f"{trigger.id}:{key}"
    events = AutomationEventRepository(session)
    existing = await events.get_by_provider(
        trigger.account_id, EVENT_SOURCE_API, provider_event_id
    )
    if existing is not None:
        if existing.payload != payload:
            raise ConflictError(
                "automation.idempotency_conflict",
                "相同 Idempotency-Key 携带了不同的 payload",
            )
        return {"event_id": existing.id, "duplicate": True}
    moment = now or datetime.now(UTC)
    trigger.token_last_used_at = moment
    await session.flush()
    event, inserted = await events.insert_if_absent(
        account_id=trigger.account_id,
        source=EVENT_SOURCE_API,
        provider_event_id=provider_event_id,
        event_type=API_EVENT_TYPE,
        payload=payload,
        target_trigger_id=trigger.id,
        created_at=moment,
    )
    return {"event_id": event.id, "duplicate": not inserted}


async def _load_automation(
    session: AsyncSession, account_id: str, automation_id: str
) -> Automation | None:
    row = await AutomationRepository(session).get_for_account(account_id, automation_id)
    if row is None or row.archived_at is not None or row.status != "active":
        return None
    return row


async def _source_depth_async(
    session: AsyncSession, event: AutomationEvent, automation_id: str
) -> tuple[int, bool]:
    if event.source != EVENT_SOURCE_INTERNAL or not event.source_run_id:
        return 0, False
    source_run = await session.get(Run, event.source_run_id)
    if source_run is None or source_run.account_id != event.account_id:
        return 0, False
    if source_run.source_automation_id == automation_id:
        return 0, True
    depth = 0
    if source_run.source_occurrence_id:
        source_occurrence = await session.get(
            AutomationOccurrence, source_run.source_occurrence_id
        )
        if source_occurrence is not None:
            depth = int(source_occurrence.depth or 0)
    return depth + 1, False


def _skipped_occurrence_values(
    automation: Automation,
    trigger: AutomationTrigger,
    event: AutomationEvent,
    *,
    dedupe_key: str,
    error_code: str,
    depth: int,
    title: str,
    goal: str,
    run_config: dict[str, Any],
    now: datetime,
) -> dict[str, Any]:
    return {
        "automation_id": automation.id,
        "trigger_id": trigger.id,
        "trigger_source": trigger.kind,
        "dedupe_key": dedupe_key,
        "scheduled_for": None,
        "title": title,
        "goal": goal,
        "run_config": run_config,
        "source_event_ids": [event.id],
        "depth": depth,
        "status": "skipped",
        "error_code": error_code,
        "error_message": error_code,
        "created_at": now,
        "updated_at": now,
    }


async def _materialize_event(
    session: AsyncSession,
    event: AutomationEvent,
    settings: Settings,
    now: datetime,
) -> bool:
    trigger_repo = AutomationTriggerRepository(session)
    occurrence_repo = AutomationOccurrenceRepository(session)

    if event.target_trigger_id:
        trigger = await trigger_repo.get_by_id(event.target_trigger_id)
        if (
            trigger is None
            or trigger.account_id != event.account_id
            or trigger.kind != "api"
            or not trigger.enabled
        ):
            return True
        automation = await _load_automation(
            session, event.account_id, trigger.automation_id
        )
        if automation is None:
            return True
        triggers = [(trigger, automation)]
    else:
        candidate_triggers = await trigger_repo.list_event_triggers(
            event.account_id, event.event_type
        )
        triggers = []
        for trigger in candidate_triggers:
            if not event_filter_matches(trigger.event_filter or {}, event.payload):
                continue
            automation = await _load_automation(
                session, event.account_id, trigger.automation_id
            )
            if automation is not None:
                triggers.append((trigger, automation))

    for trigger, automation in triggers:
        dedupe_key = f"event:{event.id}"
        existing = await occurrence_repo.get_by_dedupe(
            event.account_id, automation.id, trigger.id, dedupe_key
        )
        if existing is not None:
            continue
        depth, self_trigger = await _source_depth_async(session, event, automation.id)
        if self_trigger:
            depth = 0
            template_ctx = build_context(
                automation_name=automation.name,
                trigger_id=trigger.id,
                trigger_kind=trigger.kind,
                event_id=event.id,
                event_type=event.event_type,
                source=trigger.kind,
                payload=event.payload,
            )
            title = render_template(automation.title_template, template_ctx)[:200]
            goal = render_template(automation.goal_template, template_ctx)
            await occurrence_repo.insert_if_absent(
                account_id=event.account_id,
                values=_skipped_occurrence_values(
                    automation,
                    trigger,
                    event,
                    dedupe_key=dedupe_key,
                    error_code="automation.self_trigger",
                    depth=0,
                    title=title or automation.name,
                    goal=goal,
                    run_config=_automation_run_config(automation),
                    now=now,
                ),
            )
            continue
        if depth > settings.automation_max_chain_depth:
            template_ctx = build_context(
                automation_name=automation.name,
                trigger_id=trigger.id,
                trigger_kind=trigger.kind,
                event_id=event.id,
                event_type=event.event_type,
                source=trigger.kind,
                payload=event.payload,
            )
            title = render_template(automation.title_template, template_ctx)[:200]
            goal = render_template(automation.goal_template, template_ctx)
            await occurrence_repo.insert_if_absent(
                account_id=event.account_id,
                values=_skipped_occurrence_values(
                    automation,
                    trigger,
                    event,
                    dedupe_key=dedupe_key,
                    error_code="automation.chain_depth",
                    depth=depth,
                    title=title or automation.name,
                    goal=goal,
                    run_config=_automation_run_config(automation),
                    now=now,
                ),
            )
            continue
        # 事件合流:窗口内已有未派发 occurrence 时合并进该 occurrence
        if trigger.coalesce_window_seconds > 0:
            coalescible = await occurrence_repo.find_coalescible(
                automation.id,
                trigger.id,
                now - timedelta(seconds=trigger.coalesce_window_seconds),
            )
            if coalescible is not None:
                ids = list(coalescible.source_event_ids or [])
                if event.id not in ids and len(ids) < _MAX_EVENT_IDS:
                    ids.append(event.id)
                coalescible.source_event_ids = ids
                run_config = coalescible.run_config or {}
                title, goal = _render_occurrence(
                    automation,
                    trigger,
                    event=event,
                    occurrence_id=coalescible.id,
                    event_count=len(ids),
                    automation_name=run_config.get("_automation_name"),
                    title_template=run_config.get("_title_template"),
                    goal_template=run_config.get("_goal_template"),
                )
                coalescible.title = title
                coalescible.goal = goal
                await session.flush()
                continue
        occurrence_id = uuid4().hex
        title, goal = _render_occurrence(
            automation,
            trigger,
            event=event,
            occurrence_id=occurrence_id,
        )
        await occurrence_repo.insert_if_absent(
            account_id=event.account_id,
            values={
                "id": occurrence_id,
                "automation_id": automation.id,
                "trigger_id": trigger.id,
                "trigger_source": trigger.kind,
                "dedupe_key": dedupe_key,
                "scheduled_for": None,
                "title": title,
                "goal": goal,
                "run_config": _automation_run_config(automation),
                "source_event_ids": [event.id],
                "depth": depth,
                "status": "pending",
                "created_at": now,
                "updated_at": now,
            },
        )
    return True


async def process_events_once(
    factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    now: datetime | None = None,
) -> int:
    """消费一轮未处理事件(每条事件独立事务;失败不回填 processed_at)。"""
    moment = now or datetime.now(UTC)
    async with session_scope(factory) as session:
        ids = [
            row.id
            for row in await AutomationEventRepository(session).list_unprocessed(
                limit=settings.automation_batch_limit
            )
        ]
    processed = 0
    for event_id in ids:
        try:
            async with session_scope(factory) as session:
                event = await session.get(AutomationEvent, event_id)
                if event is None or event.processed_at is not None:
                    continue
                await _materialize_event(session, event, settings, moment)
                marked = await AutomationEventRepository(session).mark_processed(
                    event.id, moment
                )
                if marked:
                    processed += 1
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 单条事件失败下一轮重试
            logger.warning(
                "automation event processing failed",
                event_id=event_id,
                error=f"{type(exc).__name__}: {exc}",
            )
    return processed
