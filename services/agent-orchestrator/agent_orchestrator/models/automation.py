"""自动化任务(P0-2):automation / trigger / occurrence / 事件信封。

设计口径见 docs/contracts/automations.md:
- automation 存任务配置与执行策略,trigger 独立求值且互相 OR;
- occurrence 是单次触发台账,唯一键 (account, automation, trigger, dedupe_key);
- automation_events 是通用事件收件表(内部 run 终态 + 入站 API),
  唯一键 (account, source, provider_event_id);
- 所有业务表账号隔离,查询一律走 AccountRepository。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from database.base import AccountMixin, Base, TimestampMixin, UUIDMixin
from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

#: automation.status
AUTOMATION_ACTIVE = "active"
AUTOMATION_PAUSED = "paused"
AUTOMATION_DONE = "done"

#: automation.paused_reason
PAUSED_USER = "user"
PAUSED_FAILURES = "failures"
PAUSED_NEEDS_ATTENTION = "needs_attention"
PAUSED_QUOTA = "quota"

#: automation_triggers.kind
TRIGGER_CRON = "cron"
TRIGGER_ONCE = "once"
TRIGGER_EVENT = "event"
TRIGGER_API = "api"

#: automation_occurrences.status
OCCURRENCE_PENDING = "pending"
OCCURRENCE_QUEUED = "queued"
OCCURRENCE_RUNNING = "running"
OCCURRENCE_SUCCEEDED = "succeeded"
OCCURRENCE_FAILED = "failed"
OCCURRENCE_SKIPPED = "skipped"
OCCURRENCE_CANCELLED = "cancelled"

OCCURRENCE_TERMINAL = frozenset(
    {
        OCCURRENCE_SUCCEEDED,
        OCCURRENCE_FAILED,
        OCCURRENCE_SKIPPED,
        OCCURRENCE_CANCELLED,
    }
)
OCCURRENCE_UNDISPATCHED = frozenset({OCCURRENCE_PENDING, OCCURRENCE_QUEUED})

#: automation_events.source
EVENT_SOURCE_INTERNAL = "internal"
EVENT_SOURCE_API = "api"
EVENT_SOURCE_CONNECTOR = "connector"
EVENT_SOURCE_WEBHOOK = "webhook"

#: 会进入事件收件表的 run 终态事件(连接器事件后续按 provider 注册追加)
INTERNAL_EVENT_TYPES = frozenset(
    {
        "run.completed.v1",
        "run.failed.v1",
        "run.blocked.v1",
        "run.timeout.v1",
        "run.cancelled.v1",
    }
)

#: API 触发事件类型
API_EVENT_TYPE = "automation.api.trigger"


class Automation(UUIDMixin, AccountMixin, TimestampMixin, Base):
    """账号内的一条自动化任务配置(执行策略 + 首尾模板)。"""

    __tablename__ = "automations"
    __table_args__ = (
        Index(
            "ix_automations_account_archived_created",
            "account_id",
            "archived_at",
            "created_at",
        ),
    )

    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(String(300), default="", server_default="")
    status: Mapped[str] = mapped_column(
        String(16), default=AUTOMATION_ACTIVE, server_default=AUTOMATION_ACTIVE
    )
    paused_reason: Mapped[str | None] = mapped_column(String(24), nullable=True)
    title_template: Mapped[str] = mapped_column(String(200))
    goal_template: Mapped[str] = mapped_column(Text)
    skill_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    workspace_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    repo_ref: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    mcp_server_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    connector_providers: Mapped[list[str]] = mapped_column(JSON, default=list)
    timeout_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    token_budget: Mapped[int] = mapped_column(Integer)
    cost_budget_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_concurrent_runs: Mapped[int] = mapped_column(
        Integer, default=1, server_default="1"
    )
    max_queue_depth: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    overflow_policy: Mapped[str] = mapped_column(
        String(16), default="skip", server_default="skip"
    )
    rate_limit_max_invocations: Mapped[int] = mapped_column(
        Integer, default=50, server_default="50"
    )
    rate_limit_window_seconds: Mapped[int] = mapped_column(
        Integer, default=3600, server_default="3600"
    )
    auto_approve_plan: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true()
    )
    notify_channels: Mapped[list[str]] = mapped_column(JSON, default=lambda: ["in_app"])
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0"
    )
    backoff_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_triggered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    archived_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class AutomationTrigger(UUIDMixin, AccountMixin, TimestampMixin, Base):
    """automation 下的一个触发器(cron/once/event/api)。"""

    __tablename__ = "automation_triggers"
    __table_args__ = (
        Index("ix_automation_triggers_due", "enabled", "next_run_at"),
        Index(
            "ix_automation_triggers_account_kind_event",
            "account_id",
            "kind",
            "event_type",
        ),
        Index("uq_automation_triggers_token_hash", "token_hash", unique=True),
    )

    automation_id: Mapped[str] = mapped_column(ForeignKey("automations.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    cron_expr: Mapped[str | None] = mapped_column(String(120), nullable=True)
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    event_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    event_filter: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    misfire_policy: Mapped[str] = mapped_column(
        String(16), default="skip", server_default="skip"
    )
    coalesce_window_seconds: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0"
    )
    token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    token_prefix: Mapped[str | None] = mapped_column(String(16), nullable=True)
    token_created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    token_last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    next_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class AutomationOccurrence(UUIDMixin, AccountMixin, TimestampMixin, Base):
    """一次触发/跳过台账;run_id 一经写入不再变化。"""

    __tablename__ = "automation_occurrences"
    __table_args__ = (
        UniqueConstraint(
            "account_id",
            "automation_id",
            "trigger_id",
            "dedupe_key",
            name="uq_automation_occurrences_dedupe",
        ),
        Index("ix_automation_occurrences_status_next", "status", "next_attempt_at"),
        Index(
            "ix_automation_occurrences_automation_status_queued",
            "automation_id",
            "status",
            "queued_at",
        ),
        Index("ix_automation_occurrences_run_id", "run_id"),
    )

    automation_id: Mapped[str] = mapped_column(ForeignKey("automations.id"), index=True)
    trigger_id: Mapped[str | None] = mapped_column(
        ForeignKey("automation_triggers.id"), nullable=True, index=True
    )
    trigger_source: Mapped[str] = mapped_column(String(16))
    dedupe_key: Mapped[str] = mapped_column(String(160))
    scheduled_for: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    title: Mapped[str] = mapped_column(String(200))
    goal: Mapped[str] = mapped_column(Text)
    run_config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    source_event_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    depth: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    status: Mapped[str] = mapped_column(
        String(16), default=OCCURRENCE_PENDING, server_default=OCCURRENCE_PENDING
    )
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    queued_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    dispatched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class AutomationEvent(UUIDMixin, AccountMixin, TimestampMixin, Base):
    """通用事件信封(内部 run 终态 / API 触发;连接器事件后续复用)。"""

    __tablename__ = "automation_events"
    __table_args__ = (
        UniqueConstraint(
            "account_id",
            "source",
            "provider_event_id",
            name="uq_automation_events_provider",
        ),
        Index(
            "ix_automation_events_processed_created", "processed_at", "created_at", "id"
        ),
    )

    source: Mapped[str] = mapped_column(String(16))
    provider_event_id: Mapped[str] = mapped_column(String(200))
    event_type: Mapped[str] = mapped_column(String(100))
    source_run_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    target_trigger_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
