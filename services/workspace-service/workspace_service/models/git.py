"""会话作用域内的 Git 仓库绑定:期望状态与最近一次成功 checkout 的元数据。

只保存仓库身份、解析后的提交与安全 URL,不保存任何凭据或带凭 据的 remote。
"""

from __future__ import annotations

from typing import Any

from database.base import AccountMixin, Base, TimestampMixin, UUIDMixin
from sqlalchemy import JSON, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

SCOPE_REPO_UNIQUE = "uq_scope_git_repos_account_scope_path"
SCOPE_REPO_STATUSES = ("pending", "syncing", "ready", "failed")


class ScopeGitRepo(UUIDMixin, AccountMixin, TimestampMixin, Base):
    __tablename__ = "scope_git_repos"
    __table_args__ = (
        UniqueConstraint("account_id", "scope_key", "path", name=SCOPE_REPO_UNIQUE),
        Index("ix_scope_git_repos_account_scope", "account_id", "scope_key"),
    )

    scope_key: Mapped[str] = mapped_column(String(96), index=True)
    workspace_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    path: Mapped[str] = mapped_column(String(256), default="/workspace")
    provider: Mapped[str] = mapped_column(String(32), default="github")
    repository_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    repository: Mapped[str] = mapped_column(String(200))
    remote_url: Mapped[str] = mapped_column(String(512))
    requested_ref: Mapped[str | None] = mapped_column(String(200), nullable=True)
    resolved_commit: Mapped[str] = mapped_column(String(64))
    branch: Mapped[str | None] = mapped_column(String(200), nullable=True)
    base_commit: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="ready")
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    meta: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
