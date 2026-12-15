"""会话工作区快照:按 (account_id, scope_key) 保存最新一份工作区状态。

快照独立于沙箱运行时生命周期:沙箱过期/重建后由 ensure 自动恢复。
mode=archive 存整个工作区归档;mode=git_overlay 只存仓库元数据、脏文件/
未跟踪文件与仓库外文件(clean 的已跟踪文件通过远端 base commit 重建)。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from database.base import AccountMixin, Base, TimestampMixin, UUIDMixin
from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

SNAPSHOT_MODES = ("archive", "git_overlay")

ACCOUNT_SCOPE_INDEX = "uq_workspace_snapshots_account_scope"


class WorkspaceSnapshot(UUIDMixin, AccountMixin, TimestampMixin, Base):
    """会话工作区最新快照(每账号每 scope_key 一行)。"""

    __tablename__ = "workspace_snapshots"
    __table_args__ = (
        UniqueConstraint("account_id", "scope_key", name=ACCOUNT_SCOPE_INDEX),
        Index("ix_workspace_snapshots_account_updated", "account_id", "updated_at"),
        Index("ix_workspace_snapshots_expires_at", "expires_at"),
    )

    scope_key: Mapped[str] = mapped_column(String(96), index=True)
    workspace_id: Mapped[str | None] = mapped_column(String(32))
    run_id: Mapped[str | None] = mapped_column(String(32))
    version: Mapped[int] = mapped_column(Integer, default=1)
    mode: Mapped[str] = mapped_column(String(16), default="archive")
    storage: Mapped[str] = mapped_column(String(16), default="database")
    object_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    content_bytes: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64), default="")
    entry_count: Mapped[int] = mapped_column(Integer, default=0)
    truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    manifest: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    repos: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    warnings: Mapped[list[str]] = mapped_column(JSON, default=list)
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
