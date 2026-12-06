"""沙箱审计事件表(创建/执行/销毁,append-only)

Revision ID: a1b7c3d9e5f2
Revises: b6f1d3c8e2a7
Create Date: 2026-12-06 16:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a1b7c3d9e5f2"
down_revision: str | None = "b6f1d3c8e2a7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "sandbox_audit_events",
        sa.Column("sandbox_id", sa.String(length=32), nullable=True),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("workspace_id", sa.String(length=32), nullable=True),
        sa.Column("run_id", sa.String(length=32), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("detail", sa.JSON(), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sandbox_audit_events")),
    )
    op.create_index(
        op.f("ix_sandbox_audit_events_account_id"),
        "sandbox_audit_events",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_sandbox_audit_events_action"),
        "sandbox_audit_events",
        ["action"],
        unique=False,
    )
    op.create_index(
        "ix_sandbox_audit_events_account_created",
        "sandbox_audit_events",
        ["account_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_sandbox_audit_events_sandbox_created",
        "sandbox_audit_events",
        ["sandbox_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_sandbox_audit_events_sandbox_created",
        table_name="sandbox_audit_events",
    )
    op.drop_index(
        "ix_sandbox_audit_events_account_created",
        table_name="sandbox_audit_events",
    )
    op.drop_index(
        op.f("ix_sandbox_audit_events_action"), table_name="sandbox_audit_events"
    )
    op.drop_index(
        op.f("ix_sandbox_audit_events_account_id"), table_name="sandbox_audit_events"
    )
    op.drop_table("sandbox_audit_events")
