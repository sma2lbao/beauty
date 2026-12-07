"""沙箱生命周期计量表:每运行时一条 sandboxMs 事实(append-only)

Revision ID: c5e7a9b1d3f6
Revises: b3d5f7a9c1e2
Create Date: 2026-12-07 10:10:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c5e7a9b1d3f6"
down_revision: str | None = "b3d5f7a9c1e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "sandbox_usage_events",
        sa.Column("sandbox_id", sa.String(length=32), nullable=False),
        sa.Column("runtime_name", sa.String(length=128), nullable=False),
        sa.Column("workspace_id", sa.String(length=32), nullable=True),
        sa.Column("run_id", sa.String(length=32), nullable=True),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("network", sa.String(length=16), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=16), nullable=False),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sandbox_usage_events")),
    )
    op.create_index(
        op.f("ix_sandbox_usage_events_account_id"),
        "sandbox_usage_events",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_sandbox_usage_events_sandbox_id"),
        "sandbox_usage_events",
        ["sandbox_id"],
        unique=False,
    )
    # 同一运行时只计一次;ensure 重建会生成新 runtime_name
    op.create_index(
        "uq_sandbox_usage_runtime",
        "sandbox_usage_events",
        ["runtime_name"],
        unique=True,
    )
    op.create_index(
        "ix_sandbox_usage_account_ended",
        "sandbox_usage_events",
        ["account_id", "ended_at"],
        unique=False,
    )
    op.create_index(
        "ix_sandbox_usage_workspace_ended",
        "sandbox_usage_events",
        ["workspace_id", "ended_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_sandbox_usage_workspace_ended", table_name="sandbox_usage_events")
    op.drop_index("ix_sandbox_usage_account_ended", table_name="sandbox_usage_events")
    op.drop_index("uq_sandbox_usage_runtime", table_name="sandbox_usage_events")
    op.drop_index(
        op.f("ix_sandbox_usage_events_sandbox_id"), table_name="sandbox_usage_events"
    )
    op.drop_index(
        op.f("ix_sandbox_usage_events_account_id"), table_name="sandbox_usage_events"
    )
    op.drop_table("sandbox_usage_events")
