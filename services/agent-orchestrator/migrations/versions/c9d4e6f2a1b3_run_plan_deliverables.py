"""runs:计划结构化字段(expected_deliverables / verification)

Revision ID: c9d4e6f2a1b3
Revises: b7e5c3d9a2f1
Create Date: 2026-12-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c9d4e6f2a1b3"
down_revision: str | None = "b7e5c3d9a2f1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "runs",
        sa.Column(
            "expected_deliverables",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
    )
    op.add_column(
        "runs",
        sa.Column("verification", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("runs", "verification")
    op.drop_column("runs", "expected_deliverables")
