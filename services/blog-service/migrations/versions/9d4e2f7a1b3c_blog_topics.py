"""blog topics

Revision ID: 9d4e2f7a1b3c
Revises: c3f1a9d7b2e4
Create Date: 2026-12-06 10:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9d4e2f7a1b3c"
down_revision: str | None = "c3f1a9d7b2e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "blog_topics",
        sa.Column("slug", sa.String(length=120), nullable=False),
        sa.Column("title", sa.String(length=80), nullable=False),
        sa.Column("subtitle", sa.String(length=160), nullable=True),
        sa.Column("description", sa.String(length=200), nullable=False),
        sa.Column("intro_mdx", sa.Text(), nullable=False),
        sa.Column("cover_key", sa.String(length=200), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("lang", sa.String(length=16), nullable=False),
        sa.Column("source", sa.JSON(), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_blog_topics")),
    )
    op.create_index(op.f("ix_blog_topics_slug"), "blog_topics", ["slug"], unique=True)
    op.create_index(
        op.f("ix_blog_topics_status"), "blog_topics", ["status"], unique=False
    )
    op.create_index(
        op.f("ix_blog_topics_account_id"),
        "blog_topics",
        ["account_id"],
        unique=False,
    )
    with op.batch_alter_table("blog_posts") as batch_op:
        batch_op.add_column(sa.Column("topic_id", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("topic_order", sa.Integer(), nullable=True))
        batch_op.add_column(
            sa.Column("topic_part", sa.String(length=80), nullable=True)
        )
        batch_op.add_column(
            sa.Column("source_url", sa.String(length=500), nullable=True)
        )
        batch_op.create_foreign_key(
            op.f("fk_blog_posts_blog_topics_topic_id"),
            "blog_topics",
            ["topic_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index(
            op.f("ix_blog_posts_topic_id"), ["topic_id"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("blog_posts") as batch_op:
        batch_op.drop_index(op.f("ix_blog_posts_topic_id"))
        batch_op.drop_constraint(
            op.f("fk_blog_posts_blog_topics_topic_id"), type_="foreignkey"
        )
        batch_op.drop_column("source_url")
        batch_op.drop_column("topic_part")
        batch_op.drop_column("topic_order")
        batch_op.drop_column("topic_id")
    op.drop_index(op.f("ix_blog_topics_account_id"), table_name="blog_topics")
    op.drop_index(op.f("ix_blog_topics_status"), table_name="blog_topics")
    op.drop_index(op.f("ix_blog_topics_slug"), table_name="blog_topics")
    op.drop_table("blog_topics")
