"""出站 MCP 连接与授权表。

连接器服务接管 MCP Client 后，按账号保存动态 MCP Server 配置、工具缓存与
OAuth 客户端/token。凭证列只存密文，读端不暴露。

Revision ID: 9e6a2f4c1b70
Revises: 370b692c78f5
Create Date: 2026-12-16 23:30:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "9e6a2f4c1b70"
down_revision: str | None = "370b692c78f5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TIMESTAMP_COLUMNS = (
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
)


def upgrade() -> None:
    op.create_table(
        "mcp_connections",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("account_id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("url", sa.String(length=500), nullable=False),
        sa.Column(
            "protocol_version",
            sa.String(length=32),
            nullable=False,
            server_default="auto",
        ),
        sa.Column("timeout_seconds", sa.Integer(), nullable=False, server_default="10"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "auto_approve", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("tools_allowlist", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("tools_cache", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("encrypted_token", sa.Text(), nullable=True),
        sa.Column("token_hint", sa.String(length=16), nullable=True),
        sa.Column("last_status", sa.String(length=16), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        *_TIMESTAMP_COLUMNS,
        sa.UniqueConstraint("account_id", "name"),
    )
    op.create_index(
        "ix_mcp_connections_account_id",
        "mcp_connections",
        ["account_id"],
    )
    op.create_table(
        "mcp_connection_auth",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("account_id", sa.String(length=32), nullable=False),
        sa.Column("connection_id", sa.String(length=32), nullable=False),
        sa.Column("authorization_server", sa.String(length=500), nullable=True),
        sa.Column("token_endpoint", sa.String(length=500), nullable=True),
        sa.Column("client_id", sa.String(length=300), nullable=True),
        sa.Column("encrypted_client_secret", sa.Text(), nullable=True),
        sa.Column("redirect_uri", sa.String(length=500), nullable=True),
        sa.Column("encrypted_access_token", sa.Text(), nullable=True),
        sa.Column("encrypted_refresh_token", sa.Text(), nullable=True),
        sa.Column("token_type", sa.String(length=32), nullable=True),
        sa.Column("scopes", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        *_TIMESTAMP_COLUMNS,
        sa.UniqueConstraint("account_id", "connection_id"),
    )
    op.create_index(
        "ix_mcp_connection_auth_account_id",
        "mcp_connection_auth",
        ["account_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_mcp_connection_auth_account_id",
        table_name="mcp_connection_auth",
    )
    op.drop_table("mcp_connection_auth")
    op.drop_index("ix_mcp_connections_account_id", table_name="mcp_connections")
    op.drop_table("mcp_connections")
