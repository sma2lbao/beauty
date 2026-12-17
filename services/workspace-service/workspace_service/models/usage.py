"""沙箱计量 ORM:一条记录对应一个沙箱从创建到结束的完整生命周期。

与 `sandbox_audit_events` 的分工:审计记"谁在什么时候做了什么"(可含多次 exec),
计量记"这个运行时活了多久"(每个 `runtime_name` 只有一行)。销毁、过期、回收三条
路径都写这里,`runtime_name` 唯一索引保证同一运行时不会重复计量;ensure 原地重建
会生成新运行时名,因此重建前后各计一次。行不随沙箱删除。

`duration_ms` 是账号/工作区维度 `sandboxMs` 汇总的唯一数据源;行不随沙箱删除。
"""

from __future__ import annotations

from datetime import datetime

from database.base import AccountMixin, Base, TimestampMixin, UUIDMixin
from sqlalchemy import DateTime, Index, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

#: 生命周期结束原因(与写入口径一一对应;replaced = ensure 原地重建旧运行时)
SANDBOX_USAGE_REASONS = ("destroyed", "expired", "reaped", "replaced")


class SandboxUsageEvent(UUIDMixin, AccountMixin, TimestampMixin, Base):
    """沙箱生命周期计量事实;append-only,不做更新。"""

    __tablename__ = "sandbox_usage_events"
    __table_args__ = (
        # 运行时名每次重建都会变:用它做唯一键,同一行 rebuild 前后各计一次
        Index("uq_sandbox_usage_runtime", "runtime_name", unique=True),
        Index("ix_sandbox_usage_account_ended", "account_id", "ended_at"),
        Index("ix_sandbox_usage_workspace_ended", "workspace_id", "ended_at"),
    )

    sandbox_id: Mapped[str] = mapped_column(String(32), index=True)
    #: provider 侧运行时名(重建会生成新名;生命周期以它为准)
    runtime_name: Mapped[str] = mapped_column(String(128))
    workspace_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    provider: Mapped[str] = mapped_column(String(32))
    network: Mapped[str] = mapped_column(String(16))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int] = mapped_column(Integer)
    #: destroyed / expired / reaped;失败创建不计入
    reason: Mapped[str] = mapped_column(String(16))
    #: 运行时结束前从 sandboxd egress-stats 拉取的累计出网统计
    egress_allow: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0")
    )
    egress_deny: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0")
    )
    egress_bytes_in: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0")
    )
    egress_bytes_out: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0")
    )
