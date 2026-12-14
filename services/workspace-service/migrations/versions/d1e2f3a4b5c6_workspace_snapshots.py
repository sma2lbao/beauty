"""workspace_snapshots:会话工作区快照(archive / git_overlay)

Revision ID: d1e2f3a4b5c6
Revises: c5e7a9b1d3f6
Create Date: 2026-12-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d1e2f3a4b5c6"
down_revision: str | None = "c5e7a9b1d3f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "workspace_snapshots",
        sa.Column("scope_key", sa.String(length=96), nullable=False),
        sa.Column("workspace_id", sa.String(length=32), nullable=True),
        sa.Column("run_id", sa.String(length=32), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "mode", sa.String(length=16), nullable=False, server_default="archive"
        ),
        sa.Column(
            "storage", sa.String(length=16), nullable=False, server_default="database"
        ),
        sa.Column("object_key", sa.String(length=512), nullable=True),
        sa.Column("content_bytes", sa.LargeBinary(), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sha256", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("entry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "truncated", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column(
            "manifest", sa.JSON(), nullable=False, server_default=sa.text("'[]'")
        ),
        sa.Column("repos", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column(
            "warnings", sa.JSON(), nullable=False, server_default=sa.text("'[]'")
        ),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspace_snapshots")),
        sa.UniqueConstraint(
            "account_id", "scope_key", name="uq_workspace_snapshots_account_scope"
        ),
    )
    op.create_index(
        op.f("ix_workspace_snapshots_account_id"),
        "workspace_snapshots",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_workspace_snapshots_scope_key"),
        "workspace_snapshots",
        ["scope_key"],
        unique=False,
    )
    op.create_index(
        "ix_workspace_snapshots_account_updated",
        "workspace_snapshots",
        ["account_id", "updated_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_workspace_snapshots_account_updated", table_name="workspace_snapshots"
    )
    op.drop_index(
        op.f("ix_workspace_snapshots_scope_key"), table_name="workspace_snapshots"
    )
    op.drop_index(
        op.f("ix_workspace_snapshots_account_id"), table_name="workspace_snapshots"
    )
    op.drop_table("workspace_snapshots")
