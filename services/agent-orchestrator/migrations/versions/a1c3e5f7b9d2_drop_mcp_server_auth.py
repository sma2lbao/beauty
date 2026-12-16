"""drop_mcp_server_auth: HTTP MCP OAuth 授权表迁到 connector-service

HTTP MCP 的连接与 OAuth 已归 connector-service,orchestrator 只保留 stdio。
旧数据须先由运维经 DBX/数据库控制台复制到 connector-service,再执行本迁移。

Revision ID: a1c3e5f7b9d2
Revises: c9d4e6f2a1b3
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a1c3e5f7b9d2"
down_revision: str | None = "c9d4e6f2a1b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index(op.f("ix_mcp_server_auth_account_id"), table_name="mcp_server_auth")
    op.drop_table("mcp_server_auth")


def downgrade() -> None:
    op.create_table(
        "mcp_server_auth",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("account_id", sa.String(length=32), nullable=False),
        sa.Column("server_id", sa.String(length=32), nullable=False),
        sa.Column("authorization_server", sa.String(length=500), nullable=True),
        sa.Column("token_endpoint", sa.String(length=500), nullable=True),
        sa.Column("client_id", sa.String(length=300), nullable=True),
        sa.Column("encrypted_client_secret", sa.Text(), nullable=True),
        sa.Column("redirect_uri", sa.String(length=500), nullable=True),
        sa.Column("encrypted_access_token", sa.Text(), nullable=True),
        sa.Column("encrypted_refresh_token", sa.Text(), nullable=True),
        sa.Column("token_type", sa.String(length=32), nullable=True),
        sa.Column("scopes", sa.JSON(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mcp_server_auth")),
        sa.UniqueConstraint(
            "account_id", "server_id", name=op.f("uq_mcp_server_auth_account_id")
        ),
    )
    op.create_index(
        op.f("ix_mcp_server_auth_account_id"),
        "mcp_server_auth",
        ["account_id"],
        unique=False,
    )
