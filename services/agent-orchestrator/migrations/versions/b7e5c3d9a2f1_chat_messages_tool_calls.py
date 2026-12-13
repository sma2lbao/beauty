"""chat_messages:对话轮的工具调用快照(tool_calls)

Revision ID: b7e5c3d9a2f1
Revises: f4b7c2e9a1d6
Create Date: 2026-12-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7e5c3d9a2f1"
down_revision: str | None = "f4b7c2e9a1d6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 对话轮的过程项快照:[{name,arguments,ok,detail,risk,decision,...}]
    # 与 run.tool.called.v1 的展示字段同形,刷新/回放时由前端复用工具卡渲染。
    op.add_column(
        "chat_messages",
        sa.Column(
            "tool_calls", sa.JSON(), nullable=False, server_default=sa.text("'[]'")
        ),
    )


def downgrade() -> None:
    op.drop_column("chat_messages", "tool_calls")
