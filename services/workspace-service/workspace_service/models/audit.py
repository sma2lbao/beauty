"""沙箱审计 ORM:append-only 的创建/执行/销毁事件(账号级)。

与 `sandboxes` 解耦:沙箱销毁后审计行仍在,供事后追溯。`duration_ms` 同时是
后续 `sandboxMs` 账号计量的数据源(当前只记单次执行时长)。
"""

from __future__ import annotations

from typing import Any

from database.base import AccountMixin, Base, TimestampMixin, UUIDMixin
from sqlalchemy import JSON, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

#: 审计动作(与路由/内部判定入口对应,不要写成自由文本)
SANDBOX_AUDIT_ACTIONS = (
    "sandbox.create",
    "sandbox.exec",
    "sandbox.destroy",
    "sandbox.egress",
    "sandbox.git.checkout",
    "sandbox.git.sync",
)


class SandboxAuditEvent(UUIDMixin, AccountMixin, TimestampMixin, Base):
    """一次沙箱动作的审计事实;只 add/查询,没有更新/删除入口。"""

    __tablename__ = "sandbox_audit_events"
    __table_args__ = (
        Index("ix_sandbox_audit_events_account_created", "account_id", "created_at"),
        Index("ix_sandbox_audit_events_sandbox_created", "sandbox_id", "created_at"),
    )

    #: 沙箱按 id 关联;创建在落库前就失败时可以为空(只记账号级事实)
    sandbox_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    action: Mapped[str] = mapped_column(String(32), index=True)
    #: success / failure;拒绝类动作(status=denied)以后加动作时再启用
    status: Mapped[str] = mapped_column(String(16), default="success")
    workspace_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    #: 执行耗时(单次 exec);创建/销毁为空
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: 动作上下文:argv/env 键名/exit_code/错误码等,不含密钥与 env 值
    detail: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default="{}"
    )
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
