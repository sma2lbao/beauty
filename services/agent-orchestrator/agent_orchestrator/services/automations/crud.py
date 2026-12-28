"""自动化 CRUD:创建/列表/详情/局部更新。"""

from __future__ import annotations

from datetime import UTC, datetime

from common.errors import AppError, QuotaExceededError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_orchestrator.core.config import Settings
from agent_orchestrator.models.automation import AUTOMATION_ACTIVE, Automation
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
)
from agent_orchestrator.services import pagination
from agent_orchestrator.services.automations.manage_common import (
    _build_trigger,
    _read_automation,
    _to_automation_read,
    _validate_channels,
    _validate_policies,
    require_enabled,
)
from agent_orchestrator.services.automations.templates import validate_template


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
