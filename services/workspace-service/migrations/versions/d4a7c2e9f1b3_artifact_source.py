"""交付物来源字段(source):记录 report/skill/mcp/sandbox/reply 等来源

Revision ID: d4a7c2e9f1b3
Revises: c9e1a4f7b2d6
Create Date: 2026-12-29 00:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4a7c2e9f1b3"
down_revision: str | None = "c9e1a4f7b2d6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("workspace_artifacts") as batch_op:
        batch_op.add_column(sa.Column("source", sa.String(length=32), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("workspace_artifacts") as batch_op:
        batch_op.drop_column("source")
