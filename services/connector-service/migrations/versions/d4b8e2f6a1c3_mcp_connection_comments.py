"""补齐 MCP 连接/授权表的列注释。

9e6a2f4c1b70 建表时未写入模型声明的列注释;本迁移补齐,保证 alembic check
与模型一致。

Revision ID: d4b8e2f6a1c3
Revises: 9e6a2f4c1b70
Create Date: 2026-12-17 01:20:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "d4b8e2f6a1c3"
down_revision: str | None = "9e6a2f4c1b70"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        return
    op.alter_column(
        "mcp_connections",
        "name",
        comment="账号内展示名/工具命名空间",
    )
    op.alter_column(
        "mcp_connections",
        "url",
        comment="Streamable HTTP MCP 端点",
    )
    op.alter_column(
        "mcp_connections",
        "protocol_version",
        comment="auto / 2025-03-26 / 2026-07-28",
    )
    op.alter_column(
        "mcp_connection_auth",
        "connection_id",
        comment="关联 mcp_connections.id(服务层同事务清理)",
    )


def downgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        return
    op.alter_column("mcp_connection_auth", "connection_id", comment=None)
    op.alter_column("mcp_connections", "protocol_version", comment=None)
    op.alter_column("mcp_connections", "url", comment=None)
    op.alter_column("mcp_connections", "name", comment=None)
