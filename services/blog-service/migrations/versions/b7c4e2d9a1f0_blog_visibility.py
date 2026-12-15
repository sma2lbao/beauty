"""blog visibility

Revision ID: b7c4e2d9a1f0
Revises: 9d4e2f7a1b3c
Create Date: 2026-12-16 00:50:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b7c4e2d9a1f0"
down_revision: str | None = "9d4e2f7a1b3c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table, index in (
        ("blog_posts", "ix_blog_posts_visibility"),
        ("blog_topics", "ix_blog_topics_visibility"),
        ("blog_media", "ix_blog_media_visibility"),
    ):
        with op.batch_alter_table(table) as batch_op:
            batch_op.add_column(
                sa.Column(
                    "visibility",
                    sa.String(length=16),
                    nullable=False,
                    server_default="public",
                )
            )
            batch_op.create_index(index, ["visibility"], unique=False)


def downgrade() -> None:
    for table, index in (
        ("blog_media", "ix_blog_media_visibility"),
        ("blog_topics", "ix_blog_topics_visibility"),
        ("blog_posts", "ix_blog_posts_visibility"),
    ):
        with op.batch_alter_table(table) as batch_op:
            batch_op.drop_index(index)
            batch_op.drop_column("visibility")
