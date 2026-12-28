"""automations/triggers/occurrences/events(P0-2)

Revision ID: a7d1e4c8b2f9
Revises: b2d4f6a8c1e3
Create Date: 2026-12-27 23:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7d1e4c8b2f9"
down_revision: str | None = "b2d4f6a8c1e3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "automations",
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column(
            "description", sa.String(length=300), nullable=False, server_default=""
        ),
        sa.Column(
            "status", sa.String(length=16), nullable=False, server_default="active"
        ),
        sa.Column("paused_reason", sa.String(length=24), nullable=True),
        sa.Column("title_template", sa.String(length=200), nullable=False),
        sa.Column("goal_template", sa.Text(), nullable=False),
        sa.Column("skill_id", sa.String(length=80), nullable=True),
        sa.Column("model", sa.String(length=120), nullable=True),
        sa.Column("workspace_id", sa.String(length=32), nullable=True),
        sa.Column("repo_ref", sa.JSON(), nullable=True),
        sa.Column("mcp_server_ids", sa.JSON(), nullable=False),
        sa.Column("connector_providers", sa.JSON(), nullable=False),
        sa.Column("timeout_seconds", sa.Integer(), nullable=True),
        sa.Column("token_budget", sa.Integer(), nullable=False),
        sa.Column("cost_budget_usd", sa.Float(), nullable=True),
        sa.Column(
            "max_concurrent_runs", sa.Integer(), nullable=False, server_default="1"
        ),
        sa.Column("max_queue_depth", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "overflow_policy",
            sa.String(length=16),
            nullable=False,
            server_default="skip",
        ),
        sa.Column(
            "rate_limit_max_invocations",
            sa.Integer(),
            nullable=False,
            server_default="50",
        ),
        sa.Column(
            "rate_limit_window_seconds",
            sa.Integer(),
            nullable=False,
            server_default="3600",
        ),
        sa.Column(
            "auto_approve_plan",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column("notify_channels", sa.JSON(), nullable=False),
        sa.Column(
            "consecutive_failures", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("backoff_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_triggered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("account_id", sa.String(length=32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_automations")),
    )
    op.create_index(op.f("ix_automations_account_id"), "automations", ["account_id"])
    op.create_index(
        "ix_automations_account_archived_created",
        "automations",
        ["account_id", "archived_at", "created_at"],
    )

    op.create_table(
        "automation_triggers",
        sa.Column("automation_id", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column(
            "enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
        sa.Column("cron_expr", sa.String(length=120), nullable=True),
        sa.Column("timezone", sa.String(length=64), nullable=True),
        sa.Column("run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("event_type", sa.String(length=100), nullable=True),
        sa.Column("event_filter", sa.JSON(), nullable=False),
        sa.Column(
            "misfire_policy",
            sa.String(length=16),
            nullable=False,
            server_default="skip",
        ),
        sa.Column(
            "coalesce_window_seconds", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("token_hash", sa.String(length=64), nullable=True),
        sa.Column("token_prefix", sa.String(length=16), nullable=True),
        sa.Column("token_created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("token_last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("account_id", sa.String(length=32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["automation_id"],
            ["automations.id"],
            name=op.f("fk_automation_triggers_automation_id_automations"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_automation_triggers")),
    )
    op.create_index(
        op.f("ix_automation_triggers_account_id"),
        "automation_triggers",
        ["account_id"],
    )
    op.create_index(
        op.f("ix_automation_triggers_automation_id"),
        "automation_triggers",
        ["automation_id"],
    )
    op.create_index(
        "ix_automation_triggers_due",
        "automation_triggers",
        ["enabled", "next_run_at"],
    )
    op.create_index(
        "ix_automation_triggers_account_kind_event",
        "automation_triggers",
        ["account_id", "kind", "event_type"],
    )
    op.create_index(
        "uq_automation_triggers_token_hash",
        "automation_triggers",
        ["token_hash"],
        unique=True,
    )

    op.create_table(
        "automation_occurrences",
        sa.Column("automation_id", sa.String(length=32), nullable=False),
        sa.Column("trigger_id", sa.String(length=32), nullable=True),
        sa.Column("trigger_source", sa.String(length=16), nullable=False),
        sa.Column("dedupe_key", sa.String(length=160), nullable=False),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("run_config", sa.JSON(), nullable=False),
        sa.Column("source_event_ids", sa.JSON(), nullable=False),
        sa.Column("depth", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "status", sa.String(length=16), nullable=False, server_default="pending"
        ),
        sa.Column("run_id", sa.String(length=32), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("account_id", sa.String(length=32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["automation_id"],
            ["automations.id"],
            name=op.f("fk_automation_occurrences_automation_id_automations"),
        ),
        sa.ForeignKeyConstraint(
            ["trigger_id"],
            ["automation_triggers.id"],
            name=op.f("fk_automation_occurrences_trigger_id_automation_triggers"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_automation_occurrences")),
        sa.UniqueConstraint(
            "account_id",
            "automation_id",
            "trigger_id",
            "dedupe_key",
            name="uq_automation_occurrences_dedupe",
        ),
    )
    op.create_index(
        op.f("ix_automation_occurrences_account_id"),
        "automation_occurrences",
        ["account_id"],
    )
    op.create_index(
        op.f("ix_automation_occurrences_automation_id"),
        "automation_occurrences",
        ["automation_id"],
    )
    op.create_index(
        op.f("ix_automation_occurrences_trigger_id"),
        "automation_occurrences",
        ["trigger_id"],
    )
    op.create_index(
        "ix_automation_occurrences_status_next",
        "automation_occurrences",
        ["status", "next_attempt_at"],
    )
    op.create_index(
        "ix_automation_occurrences_automation_status_queued",
        "automation_occurrences",
        ["automation_id", "status", "queued_at"],
    )
    op.create_index(
        "ix_automation_occurrences_run_id", "automation_occurrences", ["run_id"]
    )

    op.create_table(
        "automation_events",
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("provider_event_id", sa.String(length=200), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("source_run_id", sa.String(length=32), nullable=True),
        sa.Column("target_trigger_id", sa.String(length=32), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("account_id", sa.String(length=32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_automation_events")),
        sa.UniqueConstraint(
            "account_id",
            "source",
            "provider_event_id",
            name="uq_automation_events_provider",
        ),
    )
    op.create_index(
        op.f("ix_automation_events_account_id"), "automation_events", ["account_id"]
    )
    op.create_index(
        "ix_automation_events_processed_created",
        "automation_events",
        ["processed_at", "created_at", "id"],
    )

    with op.batch_alter_table("runs") as batch_op:
        batch_op.add_column(
            sa.Column("source_automation_id", sa.String(length=32), nullable=True)
        )
        batch_op.add_column(
            sa.Column("source_occurrence_id", sa.String(length=32), nullable=True)
        )
        batch_op.add_column(sa.Column("token_budget", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("cost_budget_usd", sa.Float(), nullable=True))
        batch_op.add_column(
            sa.Column(
                "auto_approve_plan",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            )
        )
    op.create_index(
        op.f("ix_runs_source_automation_id"), "runs", ["source_automation_id"]
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_runs_source_automation_id"), table_name="runs")
    with op.batch_alter_table("runs") as batch_op:
        batch_op.drop_column("auto_approve_plan")
        batch_op.drop_column("cost_budget_usd")
        batch_op.drop_column("token_budget")
        batch_op.drop_column("source_occurrence_id")
        batch_op.drop_column("source_automation_id")
    op.drop_index(
        "ix_automation_events_processed_created", table_name="automation_events"
    )
    op.drop_index(
        op.f("ix_automation_events_account_id"), table_name="automation_events"
    )
    op.drop_table("automation_events")
    op.drop_index(
        "ix_automation_occurrences_run_id", table_name="automation_occurrences"
    )
    op.drop_index(
        "ix_automation_occurrences_automation_status_queued",
        table_name="automation_occurrences",
    )
    op.drop_index(
        "ix_automation_occurrences_status_next", table_name="automation_occurrences"
    )
    op.drop_index(
        op.f("ix_automation_occurrences_trigger_id"),
        table_name="automation_occurrences",
    )
    op.drop_index(
        op.f("ix_automation_occurrences_automation_id"),
        table_name="automation_occurrences",
    )
    op.drop_index(
        op.f("ix_automation_occurrences_account_id"),
        table_name="automation_occurrences",
    )
    op.drop_table("automation_occurrences")
    op.drop_index("uq_automation_triggers_token_hash", table_name="automation_triggers")
    op.drop_index(
        "ix_automation_triggers_account_kind_event", table_name="automation_triggers"
    )
    op.drop_index("ix_automation_triggers_due", table_name="automation_triggers")
    op.drop_index(
        op.f("ix_automation_triggers_automation_id"), table_name="automation_triggers"
    )
    op.drop_index(
        op.f("ix_automation_triggers_account_id"), table_name="automation_triggers"
    )
    op.drop_table("automation_triggers")
    op.drop_index("ix_automations_account_archived_created", table_name="automations")
    op.drop_index(op.f("ix_automations_account_id"), table_name="automations")
    op.drop_table("automations")
