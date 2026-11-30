"""blog media table

Revision ID: c3f1a9d7b2e4
Revises: 5802a4badbc9
Create Date: 2026-11-30 00:20:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c3f1a9d7b2e4"
down_revision: str | None = "5802a4badbc9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "blog_media",
        sa.Column("key", sa.String(length=200), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=120), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_blog_media")),
    )
    op.create_index(op.f("ix_blog_media_key"), "blog_media", ["key"], unique=True)
    op.create_index(
        op.f("ix_blog_media_account_id"), "blog_media", ["account_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_blog_media_account_id"), table_name="blog_media")
    op.drop_index(op.f("ix_blog_media_key"), table_name="blog_media")
    op.drop_table("blog_media")
