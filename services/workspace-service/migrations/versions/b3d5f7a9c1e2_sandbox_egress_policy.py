"""沙箱出网策略:allowlist 规则持久化(deny/public 为 NULL)

Revision ID: b3d5f7a9c1e2
Revises: a1b7c3d9e5f2
Create Date: 2026-12-07 10:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b3d5f7a9c1e2"
down_revision: str | None = "a1b7c3d9e5f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # SQLite 不支持裸 ALTER,统一走 batch 模式
    with op.batch_alter_table("sandboxes") as batch_op:
        batch_op.add_column(sa.Column("egress_policy", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("sandboxes") as batch_op:
        batch_op.drop_column("egress_policy")
