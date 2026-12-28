"""自动化任务 DTO(docs/contracts/automations.md §9)。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from agent_orchestrator.schemas.repo import RepoRef

TriggerKind = Literal["cron", "once", "event", "api"]
MisfirePolicy = Literal["skip", "fire_once"]
OverflowPolicy = Literal["skip", "queue"]
AutomationStatus = Literal["active", "paused", "done"]


class TriggerCreate(BaseModel):
    """创建一个触发器;kind 决定哪些字段必填(服务层统一校验)。"""

    model_config = ConfigDict(extra="forbid")

    kind: TriggerKind
    enabled: bool = True
    cron_expr: str | None = Field(default=None, max_length=120)
    timezone: str | None = Field(default=None, max_length=64)
    run_at: datetime | None = None
    event_type: str | None = Field(default=None, max_length=100)
    event_filter: dict[str, Any] = Field(default_factory=dict)
    misfire_policy: MisfirePolicy = "skip"
    coalesce_window_seconds: int = Field(default=0, ge=0, le=3600)


class TriggerUpdate(BaseModel):
    """局部更新触发器;kind 不可改。"""

    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    cron_expr: str | None = Field(default=None, max_length=120)
    timezone: str | None = Field(default=None, max_length=64)
    run_at: datetime | None = None
    event_type: str | None = Field(default=None, max_length=100)
    event_filter: dict[str, Any] | None = None
    misfire_policy: MisfirePolicy | None = None
    coalesce_window_seconds: int | None = Field(default=None, ge=0, le=3600)


class TriggerRead(BaseModel):
    id: str
    automation_id: str
    kind: str
    enabled: bool
    cron_expr: str | None = None
    timezone: str | None = None
    run_at: datetime | None = None
    event_type: str | None = None
    event_filter: dict[str, Any] = Field(default_factory=dict)
    misfire_policy: str
    coalesce_window_seconds: int = 0
    token_prefix: str | None = None
    has_token: bool = False
    next_run_at: datetime | None = None
    token_last_used_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class TriggerSecretRead(TriggerRead):
    """创建/轮换 API token:明文只返回这一次。"""

    token: str | None = None


class AutomationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=300)
    title_template: str = Field(min_length=1, max_length=200)
    goal_template: str = Field(min_length=1, max_length=20000)
    triggers: list[TriggerCreate] = Field(min_length=1, max_length=10)
    skill_id: str | None = Field(default=None, max_length=80)
    model: str | None = Field(default=None, max_length=120)
    workspace_id: str | None = Field(default=None, max_length=32)
    repo_ref: RepoRef | None = None
    mcp_server_ids: list[str] = Field(default_factory=list, max_length=10)
    connector_providers: list[str] = Field(default_factory=list, max_length=10)
    timeout_seconds: int | None = Field(default=None, ge=0, le=604800)
    token_budget: int | None = Field(default=None, ge=1000, le=10_000_000)
    cost_budget_usd: float | None = Field(default=None, gt=0, le=1_000_000)
    max_concurrent_runs: int | None = Field(default=None, ge=1, le=5)
    max_queue_depth: int = Field(default=0, ge=0, le=50)
    overflow_policy: OverflowPolicy = "skip"
    rate_limit_max_invocations: int | None = Field(default=None, ge=1, le=100000)
    rate_limit_window_seconds: int | None = Field(default=None, ge=60, le=86400)
    auto_approve_plan: bool = True
    notify_channels: list[str] = Field(default_factory=lambda: ["in_app"])


class AutomationUpdate(BaseModel):
    """局部更新任务配置与策略;triggers 走子资源。"""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=300)
    title_template: str | None = Field(default=None, min_length=1, max_length=200)
    goal_template: str | None = Field(default=None, min_length=1, max_length=20000)
    skill_id: str | None = Field(default=None, max_length=80)
    model: str | None = Field(default=None, max_length=120)
    workspace_id: str | None = Field(default=None, max_length=32)
    repo_ref: RepoRef | None = None
    mcp_server_ids: list[str] | None = Field(default=None, max_length=10)
    connector_providers: list[str] | None = Field(default=None, max_length=10)
    timeout_seconds: int | None = Field(default=None, ge=0, le=604800)
    token_budget: int | None = Field(default=None, ge=1000, le=10_000_000)
    cost_budget_usd: float | None = Field(default=None, gt=0, le=1_000_000)
    max_concurrent_runs: int | None = Field(default=None, ge=1, le=5)
    max_queue_depth: int | None = Field(default=None, ge=0, le=50)
    overflow_policy: OverflowPolicy | None = None
    rate_limit_max_invocations: int | None = Field(default=None, ge=1, le=100000)
    rate_limit_window_seconds: int | None = Field(default=None, ge=60, le=86400)
    auto_approve_plan: bool | None = None
    notify_channels: list[str] | None = None


class OccurrenceRead(BaseModel):
    id: str
    automation_id: str
    trigger_id: str | None = None
    trigger_source: str
    scheduled_for: datetime | None = None
    title: str
    goal: str
    status: str
    run_id: str | None = None
    depth: int = 0
    attempts: int = 0
    error_code: str | None = None
    error_message: str | None = None
    queued_at: datetime | None = None
    dispatched_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime


class OccurrencePage(BaseModel):
    items: list[OccurrenceRead]
    next_cursor: str | None = None


class AutomationRead(BaseModel):
    id: str
    name: str
    description: str
    status: str
    paused_reason: str | None = None
    title_template: str
    goal_template: str
    triggers: list[TriggerRead] = Field(default_factory=list)
    skill_id: str | None = None
    model: str | None = None
    workspace_id: str | None = None
    repo_ref: dict[str, Any] | None = None
    mcp_server_ids: list[str] = Field(default_factory=list)
    connector_providers: list[str] = Field(default_factory=list)
    timeout_seconds: int | None = None
    token_budget: int
    cost_budget_usd: float | None = None
    max_concurrent_runs: int
    max_queue_depth: int
    overflow_policy: str
    rate_limit_max_invocations: int
    rate_limit_window_seconds: int
    auto_approve_plan: bool
    notify_channels: list[str] = Field(default_factory=lambda: ["in_app"])
    consecutive_failures: int
    backoff_until: datetime | None = None
    next_run_at: datetime | None = None
    last_triggered_at: datetime | None = None
    latest_occurrence: OccurrenceRead | None = None
    created_at: datetime
    updated_at: datetime


class AutomationPage(BaseModel):
    items: list[AutomationRead]
    next_cursor: str | None = None


class AutomationCreated(AutomationRead):
    """创建响应:额外的 API trigger 明文 token(只此一次)。"""

    trigger_tokens: dict[str, str] = Field(default_factory=dict)


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["cron", "once", "event", "api"] = "cron"
    cron_expr: str | None = Field(default=None, max_length=120)
    timezone: str | None = Field(default=None, max_length=64)
    run_at: datetime | None = None


class PreviewResponse(BaseModel):
    next_runs: list[datetime] = Field(default_factory=list)


class FireResponse(BaseModel):
    event_id: str
    duplicate: bool = False


class AutomationPauseResult(BaseModel):
    status: str
    paused_reason: str | None = None


class AutomationManualRun(BaseModel):
    occurrence_id: str
    status: str
