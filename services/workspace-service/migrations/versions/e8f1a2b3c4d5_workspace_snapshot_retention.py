"""workspace_snapshots:快照过期时间(保留期清理)

Revision ID: e8f1a2b3c4d5
Revises: d1e2f3a4b5c6
Create Date: 2026-12-15
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e8f1a2b3c4d5"
down_revision: str | None = "d1e2f3a4b5c6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # SQLite 不支持裸 ALTER,统一走 batch(重建表)模式
    with op.batch_alter_table("workspace_snapshots") as batch_op:
        batch_op.add_column(
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True)
        )
        batch_op.create_index(
            op.f("ix_workspace_snapshots_expires_at"), ["expires_at"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("workspace_snapshots") as batch_op:
        batch_op.drop_index(op.f("ix_workspace_snapshots_expires_at"))
        batch_op.drop_column("expires_at")
