"""chat_message_stats:每轮对话的统计快照(SSE stats 帧 / 会话统计 API)

Revision ID: b3f8d2a6c9e1
Revises: a7d1e4c8b2f9
Create Date: 2027-01-02 17:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b3f8d2a6c9e1"
down_revision: str | None = "a7d1e4c8b2f9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chat_message_stats",
        sa.Column("conversation_id", sa.String(length=32), nullable=False),
        sa.Column("user_message_id", sa.String(length=32), nullable=False),
        sa.Column("assistant_message_id", sa.String(length=32), nullable=True),
        sa.Column("run_id", sa.String(length=32), nullable=True),
        sa.Column("model", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("calls", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tool_calls", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "completion_tokens", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("total_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "cache_read_tokens", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column(
            "cache_write_tokens", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("cost_usd", sa.Float(), nullable=True),
        sa.Column("ttft_ms", sa.Integer(), nullable=True),
        sa.Column("first_text_ms", sa.Integer(), nullable=True),
        sa.Column("model_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tool_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("generation_ms", sa.Integer(), nullable=True),
        sa.Column("generated_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tps", sa.Float(), nullable=True),
        sa.Column("context_used_tokens", sa.Integer(), nullable=True),
        sa.Column("context_window_tokens", sa.Integer(), nullable=True),
        sa.Column("context_breakdown", sa.JSON(), nullable=True),
        sa.Column("by_model", sa.JSON(), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["assistant_message_id"],
            ["chat_messages.id"],
            name=op.f("fk_chat_message_stats_chat_messages_assistant_message_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.id"],
            name=op.f("fk_chat_message_stats_conversations_conversation_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_message_id"],
            ["chat_messages.id"],
            name=op.f("fk_chat_message_stats_chat_messages_user_message_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chat_message_stats")),
        sa.UniqueConstraint(
            "account_id",
            "user_message_id",
            name="uq_chat_message_stats_user_message",
        ),
    )
    op.create_index(
        op.f("ix_chat_message_stats_account_id"),
        "chat_message_stats",
        ["account_id"],
    )
    op.create_index(
        op.f("ix_chat_message_stats_assistant_message_id"),
        "chat_message_stats",
        ["assistant_message_id"],
    )
    op.create_index(
        op.f("ix_chat_message_stats_conversation_id"),
        "chat_message_stats",
        ["conversation_id"],
    )
    op.create_index(
        "ix_chat_message_stats_account_conversation",
        "chat_message_stats",
        ["account_id", "conversation_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_chat_message_stats_account_conversation",
        table_name="chat_message_stats",
    )
    op.drop_index(
        op.f("ix_chat_message_stats_conversation_id"),
        table_name="chat_message_stats",
    )
    op.drop_index(
        op.f("ix_chat_message_stats_assistant_message_id"),
        table_name="chat_message_stats",
    )
    op.drop_index(
        op.f("ix_chat_message_stats_account_id"),
        table_name="chat_message_stats",
    )
    op.drop_table("chat_message_stats")
