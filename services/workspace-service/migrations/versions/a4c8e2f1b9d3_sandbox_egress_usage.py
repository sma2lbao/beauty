"""sandbox_usage_events:累计出网统计(allow/deny/bytes_in/bytes_out)

Revision ID: a4c8e2f1b9d3
Revises: e8f1a2b3c4d5
Create Date: 2026-12-17
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a4c8e2f1b9d3"
down_revision: str | None = "e8f1a2b3c4d5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # SQLite 不支持裸 ALTER,统一走 batch 模式
    with op.batch_alter_table("sandbox_usage_events") as batch_op:
        for column in (
            "egress_allow",
            "egress_deny",
            "egress_bytes_in",
            "egress_bytes_out",
        ):
            batch_op.add_column(
                sa.Column(
                    column,
                    sa.Integer(),
                    nullable=False,
                    server_default=sa.text("0"),
                )
            )


def downgrade() -> None:
    with op.batch_alter_table("sandbox_usage_events") as batch_op:
        for column in (
            "egress_bytes_out",
            "egress_bytes_in",
            "egress_deny",
            "egress_allow",
        ):
            batch_op.drop_column(column)
