"""沙箱生命周期计量:销毁/过期/回收三条路径写一条 `sandbox_usage_events`。

`SandboxInstance` 行会在销毁时删除、过期回收后保留为 stopped,单看行无法长期
汇总 `sandboxMs`。这里把"创建 → 结束"的时长冻结成 append-only 事实:

- 销毁:`destroy_sandbox` 在删行前写,reason=destroyed;
- 过期回收:reaper 回写 stopped 时写,reason=reaped;
- 运行前发现过期:`_ensure_usable` 主动销毁时写,reason=expired。

同一 `sandbox_id` 只写一次(唯一索引 + 先查后写),重复路径不会双计。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from workspace_service.models.sandbox import SandboxInstance
from workspace_service.models.usage import SandboxUsageEvent


def _as_utc(value: datetime) -> datetime:
    """sqlite 的 DateTime 会丢 tzinfo(按 UTC 存),汇总前补回 UTC。"""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


@dataclass(frozen=True)
class UsageSnapshot:
    """记录计量所需的沙箱事实快照;在行被删除/改写前取。"""

    sandbox_id: str
    runtime_name: str
    account_id: str
    workspace_id: str | None
    run_id: str | None
    provider: str
    network: str
    started_at: datetime
    egress_allow: int = 0
    egress_deny: int = 0
    egress_bytes_in: int = 0
    egress_bytes_out: int = 0


def _egress_int(meta: Any, key: str) -> int:
    stats = meta.get("egress_stats") if isinstance(meta, dict) else None
    raw = stats.get(key) if isinstance(stats, dict) else None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return 0
    return max(0, int(raw))


def _runtime_started(record: SandboxInstance) -> datetime:
    """运行时启动时间(ensure 重建后会更新);旧行回退 created_at。"""
    raw = (record.meta or {}).get("runtime_started_at")
    if isinstance(raw, str):
        try:
            return _as_utc(datetime.fromisoformat(raw))
        except ValueError:
            pass
    return _as_utc(record.created_at)


def snapshot(record: SandboxInstance) -> UsageSnapshot:
    meta = record.meta or {}
    return UsageSnapshot(
        sandbox_id=record.id,
        runtime_name=record.external_name,
        account_id=record.account_id,
        workspace_id=record.workspace_id,
        run_id=record.run_id,
        provider=record.provider,
        network=record.network,
        started_at=_runtime_started(record),
        egress_allow=_egress_int(meta, "allow"),
        egress_deny=_egress_int(meta, "deny"),
        egress_bytes_in=_egress_int(meta, "bytes_in"),
        egress_bytes_out=_egress_int(meta, "bytes_out"),
    )


async def record_from_snapshot(
    session: AsyncSession,
    data: UsageSnapshot,
    *,
    ended_at: datetime,
    reason: str,
) -> bool:
    """写一条生命周期计量;已存在(同 runtime_name)时跳过并返回 False。"""
    existing = await session.scalar(
        select(SandboxUsageEvent.id).where(
            SandboxUsageEvent.runtime_name == data.runtime_name
        )
    )
    if existing is not None:
        return False
    started = _as_utc(data.started_at)
    ended = _as_utc(ended_at)
    if ended < started:
        ended = started
    event = SandboxUsageEvent(
        account_id=data.account_id,
        sandbox_id=data.sandbox_id,
        runtime_name=data.runtime_name,
        workspace_id=data.workspace_id,
        run_id=data.run_id,
        provider=data.provider,
        network=data.network,
        started_at=started,
        ended_at=ended,
        duration_ms=int((ended - started).total_seconds() * 1000),
        reason=reason,
        egress_allow=data.egress_allow,
        egress_deny=data.egress_deny,
        egress_bytes_in=data.egress_bytes_in,
        egress_bytes_out=data.egress_bytes_out,
    )
    try:
        # 唯一键兜底并发(销毁与回收同时收尾):冲突只回滚这个 SAVEPOINT
        async with session.begin_nested():
            session.add(event)
            await session.flush()
    except IntegrityError:
        return False
    return True


async def record_usage(
    session: AsyncSession,
    record: SandboxInstance,
    *,
    ended_at: datetime,
    reason: str,
) -> bool:
    """便捷入口:行还在时直接取快照写计量。"""
    return await record_from_snapshot(
        session, snapshot(record), ended_at=ended_at, reason=reason
    )


async def summarize(
    session: AsyncSession,
    account_id: str,
    *,
    start: datetime,
    end: datetime,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """按账号汇总窗口内的 sandboxMs;附带按工作区/网络模式的拆分。"""
    conditions = [
        SandboxUsageEvent.account_id == account_id,
        SandboxUsageEvent.ended_at >= start,
        SandboxUsageEvent.ended_at <= end,
    ]
    if workspace_id is not None:
        conditions.append(SandboxUsageEvent.workspace_id == workspace_id)

    total = await session.execute(
        select(
            func.coalesce(func.sum(SandboxUsageEvent.duration_ms), 0),
            func.count(),
            func.coalesce(func.sum(SandboxUsageEvent.egress_allow), 0),
            func.coalesce(func.sum(SandboxUsageEvent.egress_deny), 0),
            func.coalesce(func.sum(SandboxUsageEvent.egress_bytes_in), 0),
            func.coalesce(func.sum(SandboxUsageEvent.egress_bytes_out), 0),
        ).where(*conditions)
    )
    (
        total_ms,
        sandbox_count,
        egress_allow,
        egress_deny,
        egress_bytes_in,
        egress_bytes_out,
    ) = total.one()

    async def grouped(column: Any) -> list[dict[str, Any]]:
        rows = await session.execute(
            select(
                column,
                func.coalesce(func.sum(SandboxUsageEvent.duration_ms), 0),
                func.count(),
            )
            .where(*conditions)
            .group_by(column)
            .order_by(desc(func.sum(SandboxUsageEvent.duration_ms)))
        )
        return [
            {"key": key, "total_ms": int(duration or 0), "sandbox_count": int(count)}
            for key, duration, count in rows
        ]

    return {
        "total_ms": int(total_ms or 0),
        "sandbox_count": int(sandbox_count or 0),
        "egress_allow": int(egress_allow or 0),
        "egress_deny": int(egress_deny or 0),
        "egress_bytes_in": int(egress_bytes_in or 0),
        "egress_bytes_out": int(egress_bytes_out or 0),
        "by_workspace": await grouped(SandboxUsageEvent.workspace_id),
        "by_network": await grouped(SandboxUsageEvent.network),
    }
