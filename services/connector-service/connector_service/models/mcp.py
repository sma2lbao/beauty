"""出站 MCP 连接:每个账号可配置多个远程 MCP Server。

连接定义与 OAuth 授权分表:连接表保存地址、工具目录与开关;授权表保存
动态注册的 client 与加密后的 access/refresh token。读端永不返回明文凭证。
"""

from __future__ import annotations

from datetime import datetime

from database.base import AccountMixin, Base, TimestampMixin, UUIDMixin
from sqlalchemy import JSON, Boolean, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column


class MCPConnection(UUIDMixin, AccountMixin, TimestampMixin, Base):
    __tablename__ = "mcp_connections"
    __table_args__ = (UniqueConstraint("account_id", "name"),)

    name: Mapped[str] = mapped_column(String(80), comment="账号内展示名/工具命名空间")
    url: Mapped[str] = mapped_column(String(500), comment="Streamable HTTP MCP 端点")
    protocol_version: Mapped[str] = mapped_column(
        String(32), default="auto", comment="auto / 2025-03-26 / 2026-07-28"
    )
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=10)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    auto_approve: Mapped[bool] = mapped_column(Boolean, default=False)
    tools_allowlist: Mapped[list] = mapped_column(JSON, default=list)
    tools_cache: Mapped[list] = mapped_column(JSON, default=list)
    encrypted_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_hint: Mapped[str | None] = mapped_column(String(16), nullable=True)
    last_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class MCPConnectionAuth(UUIDMixin, AccountMixin, TimestampMixin, Base):
    __tablename__ = "mcp_connection_auth"
    __table_args__ = (UniqueConstraint("account_id", "connection_id"),)

    connection_id: Mapped[str] = mapped_column(
        String(32), comment="关联 mcp_connections.id(服务层同事务清理)"
    )
    authorization_server: Mapped[str | None] = mapped_column(String(500))
    token_endpoint: Mapped[str | None] = mapped_column(String(500))
    client_id: Mapped[str | None] = mapped_column(String(300))
    encrypted_client_secret: Mapped[str | None] = mapped_column(Text)
    redirect_uri: Mapped[str | None] = mapped_column(String(500))
    encrypted_access_token: Mapped[str | None] = mapped_column(Text)
    encrypted_refresh_token: Mapped[str | None] = mapped_column(Text)
    token_type: Mapped[str | None] = mapped_column(String(32))
    scopes: Mapped[list] = mapped_column(JSON, default=list)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
