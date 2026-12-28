"""自动化派发:把 pending occurrence 变成 run(配额/预算/限流/队列在此收口)。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from common.errors import AppError, ConflictError, NotFoundError, QuotaExceededError
from common.logging import get_logger
from database.session import session_scope
from sqlalchemy.ext.asyncio import AsyncSession

from agent_orchestrator.core.config import Settings
from agent_orchestrator.models.automation import (
    AUTOMATION_ACTIVE,
    OCCURRENCE_FAILED,
    OCCURRENCE_QUEUED,
    OCCURRENCE_RUNNING,
    OCCURRENCE_SKIPPED,
    Automation,
    AutomationOccurrence,
    AutomationTrigger,
)
from agent_orchestrator.repositories import (
    AutomationOccurrenceRepository,
    AutomationRepository,
    AutomationTriggerRepository,
)
from agent_orchestrator.schemas.repo import RepoRef
from agent_orchestrator.schemas.runs import RunCreate
from agent_orchestrator.services import jobs as jobs_service
from agent_orchestrator.services import mcp as mcp_service
from agent_orchestrator.services import models as models_service
from agent_orchestrator.services import runs as runs_service
from agent_orchestrator.services import skill_packages
from agent_orchestrator.services.automations.lifecycle import (
    pause_with_reason,
    record_failure,
)
from agent_orchestrator.services.automations.notify import notify_dispatch_failed
from agent_orchestrator.services.automations.schedule import as_utc

logger = get_logger(__name__)


async def _validate_config(
    session: AsyncSession,
    container: Any,
    account_id: str,
    config: dict[str, Any],
) -> Any:
    """校验模型/技能/MCP 并返回解析后的 skill(失败抛 AppError → 永久失败)。"""
    settings: Settings = container.settings
    await models_service.validate_model(
        config.get("model"), llm=container.llm_client, settings=settings
    )
    skill = None
    skill_id = config.get("skill_id")
    if skill_id:
        skill = await skill_packages.resolve_skill(
            session, account_id, str(skill_id), container.skills
        )
        if skill is None:
            raise NotFoundError("skill.not_found", "Skill 不存在")
    mcp_ids = config.get("mcp_server_ids") or []
    if mcp_ids:
        if not settings.mcp_enabled:
            raise ConflictError("mcp.disabled", "MCP 能力未启用")
        await mcp_service.resolve_selected(session, account_id, list(mcp_ids))
    return skill


def _run_create_payload(
    occurrence: AutomationOccurrence, config: dict[str, Any]
) -> RunCreate:
    repo_ref = config.get("repo_ref")
    return RunCreate(
        title=occurrence.title,
        goal=occurrence.goal,
        workspace_id=config.get("workspace_id"),
        repo_ref=RepoRef.model_validate(repo_ref) if repo_ref else None,
        skill_id=config.get("skill_id"),
        mcp_server_ids=list(config.get("mcp_server_ids") or []),
        connector_providers=list(config.get("connector_providers") or []),
        model=config.get("model"),
        timeout_seconds=config.get("timeout_seconds"),
        token_budget=config.get("token_budget"),
        cost_budget_usd=config.get("cost_budget_usd"),
        auto_approve_plan=bool(config.get("auto_approve_plan", True)),
    )


async def _config_failure(
    session: AsyncSession,
    settings: Settings,
    automation: Automation,
    occurrence: AutomationOccurrence,
    exc: AppError,
    now: datetime,
) -> None:
    occurrence.status = OCCURRENCE_FAILED
    occurrence.error_code = exc.code
    occurrence.error_message = exc.message[:2000]
    occurrence.finished_at = now
    await session.flush()
    await record_failure(
        session,
        settings,
        automation,
        occurrence,
        error_code=exc.code,
        error_message=exc.message,
        now=now,
        pause_now=True,
    )
    await notify_dispatch_failed(session, automation, occurrence, now=now)


async def _dispatch_one(
    container: Any,
    account_id: str,
    occurrence_id: str,
    now: datetime,
) -> None:
    settings: Settings = container.settings
    factory = container.session_factory
    assert factory is not None
    async with session_scope(factory) as session:
        occ_repo = AutomationOccurrenceRepository(session)
        occurrence = await occ_repo.require_for_account(account_id, occurrence_id)
        if occurrence.status != "pending":
            return
        auto_repo = AutomationRepository(session)
        automation = await auto_repo.get_for_account(
            account_id, occurrence.automation_id
        )
        trigger: AutomationTrigger | None = None
        if occurrence.trigger_id:
            trigger = await AutomationTriggerRepository(session).get_by_id(
                occurrence.trigger_id
            )
        # 已完成的 once 自动化仍可能留有刚派发的 pending occurrence;
        # 触发器停用但尚未删除时同样允许这次已生成的 occurrence 派发。
        if (
            automation is None
            or automation.archived_at is not None
            or automation.status not in (AUTOMATION_ACTIVE, "done")
            or (occurrence.trigger_id and trigger is None)
            or (trigger is not None and trigger.account_id != account_id)
        ):
            occurrence.status = "cancelled"
            occurrence.error_code = "automation.not_active"
            occurrence.error_message = "自动化未启用"
            occurrence.finished_at = now
            await session.flush()
            return

        backoff = automation.backoff_until
        if (
            occurrence.trigger_source != "manual"
            and int(automation.consecutive_failures or 0) > 0
            and backoff is not None
            and as_utc(backoff) > now
        ):
            occurrence.status = OCCURRENCE_SKIPPED
            occurrence.error_code = "automation.failure_backoff"
            occurrence.error_message = "失败退避窗口内,跳过本次触发"
            occurrence.finished_at = now
            await session.flush()
            return

        window_start = now - timedelta(
            seconds=int(automation.rate_limit_window_seconds or 3600)
        )
        dispatched = await occ_repo.count_dispatched_since(automation.id, window_start)
        if dispatched >= int(automation.rate_limit_max_invocations or 50):
            occurrence.status = OCCURRENCE_SKIPPED
            occurrence.error_code = "automation.rate_limited"
            occurrence.error_message = "触发频率超过滚动窗口上限"
            occurrence.finished_at = now
            await session.flush()
            return

        running = await occ_repo.count_statuses(automation.id, (OCCURRENCE_RUNNING,))
        if running >= int(automation.max_concurrent_runs or 1):
            queued = await occ_repo.count_statuses(automation.id, (OCCURRENCE_QUEUED,))
            if automation.overflow_policy == "queue" and queued < int(
                automation.max_queue_depth or 0
            ):
                occurrence.status = OCCURRENCE_QUEUED
                occurrence.queued_at = now
                await session.flush()
                return
            occurrence.status = OCCURRENCE_SKIPPED
            occurrence.error_code = "automation.overlap"
            occurrence.error_message = "并发已满,跳过本次触发"
            occurrence.finished_at = now
            await session.flush()
            return

        config = occurrence.run_config or {}
        try:
            skill = await _validate_config(session, container, account_id, config)
        except AppError as exc:
            await _config_failure(session, settings, automation, occurrence, exc, now)
            return

        # 条件认领:避免多副本同时为同一条 occurrence 建 run(事务失败会整体回滚)
        if not await occ_repo.claim_pending(occurrence.id):
            return
        data = _run_create_payload(occurrence, config)
        run = await runs_service.create_run(session, account_id, data, skill=skill)
        run.source_automation_id = automation.id
        run.source_occurrence_id = occurrence.id
        await session.flush()
        if settings.jobs_enabled:
            await jobs_service.enqueue(session, account_id, "plan", run.id)
        automation.last_triggered_at = now
        await occ_repo.set_status_fields(
            occurrence.id,
            status=OCCURRENCE_RUNNING,
            run_id=run.id,
            dispatched_at=now,
            queued_at=None,
            next_attempt_at=None,
            error_code=None,
            error_message=None,
        )


async def _handle_dispatch_exception(
    container: Any,
    account_id: str,
    occurrence_id: str,
    exc: Exception,
    now: datetime,
) -> None:
    """派发事务回滚后在新事务里落失败/重试状态(配额单列,不记失败)。"""
    settings: Settings = container.settings
    factory = container.session_factory
    assert factory is not None
    async with session_scope(factory) as session:
        occ_repo = AutomationOccurrenceRepository(session)
        occurrence = await occ_repo.require_for_account(account_id, occurrence_id)
        if occurrence.status not in ("pending", "queued"):
            return
        automation = await AutomationRepository(session).get_for_account(
            account_id, occurrence.automation_id
        )
        if automation is None:
            return
        if isinstance(exc, QuotaExceededError):
            occurrence.status = OCCURRENCE_SKIPPED
            occurrence.error_code = exc.code
            occurrence.error_message = exc.message[:2000]
            occurrence.finished_at = now
            await session.flush()
            await pause_with_reason(
                session,
                automation,
                occurrence,
                "quota",
                error_code=exc.code,
                now=now,
            )
            return
        if isinstance(exc, AppError):
            occurrence.status = OCCURRENCE_FAILED
            occurrence.error_code = exc.code
            occurrence.error_message = exc.message[:2000]
            occurrence.finished_at = now
            await session.flush()
            await record_failure(
                session,
                settings,
                automation,
                occurrence,
                error_code=exc.code,
                error_message=exc.message,
                now=now,
                pause_now=True,
            )
            await notify_dispatch_failed(session, automation, occurrence, now=now)
            return
        attempts = int(occurrence.attempts or 0) + 1
        occurrence.attempts = attempts
        occurrence.error_code = "automation.run_create_failed"
        occurrence.error_message = f"{type(exc).__name__}: {exc}"[:2000]
        if attempts >= settings.automation_dispatch_max_attempts:
            occurrence.status = OCCURRENCE_FAILED
            occurrence.finished_at = now
            await session.flush()
            await record_failure(
                session,
                settings,
                automation,
                occurrence,
                error_code="automation.run_create_failed",
                error_message=occurrence.error_message,
                now=now,
            )
            await notify_dispatch_failed(session, automation, occurrence, now=now)
            return
        delay = min(
            settings.automation_dispatch_backoff_base_seconds * (2 ** (attempts - 1)),
            settings.automation_dispatch_backoff_max_seconds,
        )
        occurrence.next_attempt_at = now + timedelta(seconds=delay)
        await session.flush()


async def dispatch_pending_once(container: Any, *, now: datetime | None = None) -> int:
    """派发一轮 pending occurrence(每条独立事务;失败退避/配额暂停在此收口)。"""
    moment = now or datetime.now(UTC)
    settings: Settings = container.settings
    factory = container.session_factory
    assert factory is not None
    async with session_scope(factory) as session:
        rows = await AutomationOccurrenceRepository(session).list_pending_due(
            moment, limit=settings.automation_batch_limit
        )
        work = [(row.account_id, row.id) for row in rows]
    processed = 0
    for account_id, occurrence_id in work:
        try:
            await _dispatch_one(container, account_id, occurrence_id, moment)
            processed += 1
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 单条派发失败不影响整批
            logger.warning(
                "automation dispatch failed",
                occurrence_id=occurrence_id,
                error=f"{type(exc).__name__}: {exc}",
            )
            try:
                await _handle_dispatch_exception(
                    container, account_id, occurrence_id, exc, moment
                )
            except Exception:  # noqa: BLE001
                logger.exception(
                    "automation dispatch error handling failed",
                    occurrence_id=occurrence_id,
                )
    return processed
