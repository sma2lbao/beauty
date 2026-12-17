"""沙箱出网审计事件拉取:把 sandboxd 本地记录写入 `sandbox_audit_events`。

跨节点部署时 sandboxd 不能回调本服务,因此由本服务经既有控制面方向拉取:

- 后台循环周期性拉取运行中沙箱的事件(游标存在 `sandboxes.meta.egress_cursor`);
- 销毁/回收/过期重建前尽力再拉一次,避免运行时销毁前的最后一批事件丢失;
- 事件写入与游标推进在同一事务内,失败整体回滚,重拉幂等;
- 拉取失败只记 warning,不阻塞销毁/回收等主流程。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import structlog
from database.session import session_scope
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from workspace_service.models.sandbox import SandboxInstance
from workspace_service.repositories import CrossAccountSandboxRepository
from workspace_service.services import sandbox_audit

logger = structlog.get_logger("workspace_service.services.sandbox_egress")

DEFAULT_PAGE_LIMIT = 200
DEFAULT_MAX_PAGES = 10
DEFAULT_BATCH_SIZE = 100
CURSOR_KEY = "egress_cursor"
SYNCED_AT_KEY = "egress_synced_at"
STATS_KEY = "egress_stats"
STATS_SYNCED_AT_KEY = "egress_stats_synced_at"


def _supports(provider: Any) -> bool:
    return bool(getattr(provider, "supports_egress_events", False))


def _cursor(record: SandboxInstance) -> int:
    value = (record.meta or {}).get(CURSOR_KEY)
    return int(value) if isinstance(value, int) and not isinstance(value, bool) else 0


def _set_cursor(record: SandboxInstance, cursor: int) -> None:
    meta = dict(record.meta or {})
    meta[CURSOR_KEY] = cursor
    meta[SYNCED_AT_KEY] = datetime.now(UTC).isoformat()
    # JSON 列必须整体换新对象才能被 SQLAlchemy 识别为已修改
    record.meta = meta


def _valid_events(page: Any) -> list[dict[str, Any]]:
    """从响应页里过滤合法事件并按 seq 升序;缺 seq/形状不对直接忽略。"""
    if not isinstance(page, dict):
        return []
    raw = page.get("events")
    if not isinstance(raw, list):
        return []
    events: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        seq = item.get("seq")
        if isinstance(seq, bool) or not isinstance(seq, int):
            continue
        events.append(item)
    events.sort(key=lambda item: int(item["seq"]))
    return events


def _detail(event: dict[str, Any]) -> dict[str, Any]:
    """审计 detail:保留拉取契约字段,不落响应正文/凭据。"""
    return {
        "event_id": event.get("id"),
        "seq": event.get("seq"),
        "host": event.get("host"),
        "port": event.get("port"),
        "resolved_ip": event.get("resolved_ip"),
        "decision": event.get("decision"),
        "reason": event.get("reason"),
        "rule": event.get("rule"),
        "method": event.get("method"),
        "status": event.get("status"),
        "bytes_in": int(event.get("bytes_in") or 0),
        "bytes_out": int(event.get("bytes_out") or 0),
        "started_at": event.get("started_at"),
        "sandboxd_id": event.get("sandboxd_id"),
    }


async def _write_event(
    session: AsyncSession, record: SandboxInstance, event: dict[str, Any]
) -> None:
    decision = str(event.get("decision") or "deny")
    raw_duration = event.get("duration_ms")
    duration_ms = (
        int(raw_duration)
        if isinstance(raw_duration, (int, float)) and not isinstance(raw_duration, bool)
        else None
    )
    await sandbox_audit.record(
        session,
        account_id=record.account_id,
        action="sandbox.egress",
        status="success" if decision == "allow" else "denied",
        sandbox_id=record.id,
        workspace_id=record.workspace_id,
        run_id=record.run_id,
        duration_ms=duration_ms,
        detail=_detail(event),
    )


def _next_cursor(page: Any, current: int, events: list[dict[str, Any]]) -> int:
    cursor = current
    for event in events:
        cursor = max(cursor, int(event["seq"]))
    raw_next = page.get("next_cursor") if isinstance(page, dict) else None
    if isinstance(raw_next, int) and not isinstance(raw_next, bool):
        cursor = max(cursor, raw_next)
    return cursor


async def _apply_page(
    session: AsyncSession,
    record: SandboxInstance,
    page: Any,
    *,
    floor: int,
    update_cursor: bool,
) -> tuple[int, int, bool]:
    """写入一页事件并返回 (新增条数, 推进后的游标, 是否还有下一页)。"""
    events = _valid_events(page)
    current = _cursor(record)
    threshold = max(current, floor)
    written = 0
    for event in events:
        seq = int(event["seq"])
        if seq <= threshold:
            continue
        await _write_event(session, record, event)
        threshold = seq
        written += 1
    next_cursor = _next_cursor(page, threshold, events)
    if update_cursor and next_cursor > current:
        _set_cursor(record, next_cursor)
    has_more = bool(page.get("has_more")) if isinstance(page, dict) else False
    return written, next_cursor, has_more


async def _sync_pages(
    session: AsyncSession,
    record: SandboxInstance,
    provider: Any,
    *,
    external_name: str,
    start_cursor: int,
    update_cursor: bool,
    limit: int,
    max_pages: int,
) -> int:
    total = 0
    cursor = start_cursor
    for _ in range(max_pages):
        page = await provider.egress_events(external_name, since=cursor, limit=limit)
        written, after, has_more = await _apply_page(
            session, record, page, floor=cursor, update_cursor=update_cursor
        )
        total += written
        if after <= cursor and written == 0:
            break
        cursor = after
        if not has_more or not _valid_events(page):
            break
    return total


async def sync_record(
    session: AsyncSession,
    record: SandboxInstance,
    provider: Any,
    *,
    limit: int = DEFAULT_PAGE_LIMIT,
    max_pages: int = DEFAULT_MAX_PAGES,
) -> int:
    """在当前事务里拉取一个沙箱的事件并写审计;调用方负责提交。"""
    if not _supports(provider):
        return 0
    return await _sync_pages(
        session,
        record,
        provider,
        external_name=record.external_name,
        start_cursor=_cursor(record),
        update_cursor=True,
        limit=limit,
        max_pages=max_pages,
    )


async def sync_external_events(
    session: AsyncSession,
    record: SandboxInstance,
    provider: Any,
    *,
    external_name: str,
    start_cursor: int,
    limit: int = DEFAULT_PAGE_LIMIT,
    max_pages: int = DEFAULT_MAX_PAGES,
) -> int:
    """写入某个旧运行时的事件但不改当前行游标(重建前收尾用)。"""
    if not _supports(provider):
        return 0
    return await _sync_pages(
        session,
        record,
        provider,
        external_name=external_name,
        start_cursor=start_cursor,
        update_cursor=False,
        limit=limit,
        max_pages=max_pages,
    )


async def refresh_stats(
    session: AsyncSession,
    record: SandboxInstance,
    provider: Any,
) -> bool:
    """拉取累计出网统计写入 meta,供生命周期计量快照使用。"""
    if not _supports(provider):
        return False
    fetch = getattr(provider, "egress_stats", None)
    if fetch is None:
        return False
    try:
        stats = await fetch(record.external_name)
    except Exception as exc:  # noqa: BLE001 - 统计失败不影响销毁/回收
        logger.warning(
            "sandbox egress stats refresh failed",
            sandbox_id=record.id,
            error=str(exc)[:200],
        )
        return False
    if not isinstance(stats, dict):
        return False
    meta = dict(record.meta or {})
    meta[STATS_KEY] = stats
    meta[STATS_SYNCED_AT_KEY] = datetime.now(UTC).isoformat()
    record.meta = meta
    return True


async def sync_before_destroy(
    session: AsyncSession,
    record: SandboxInstance,
    provider: Any,
) -> int:
    """销毁前尽力同步最终事件与统计;失败只告警,不影响销毁主流程。"""
    if not _supports(provider):
        return 0
    total = 0
    try:
        total = await sync_record(session, record, provider)
    except Exception as exc:  # noqa: BLE001 - 审计拉取失败不能阻塞销毁
        logger.warning(
            "sandbox egress sync before destroy failed",
            sandbox_id=record.id,
            error=str(exc)[:200],
        )
    await refresh_stats(session, record, provider)
    return total


async def pull_sandbox(
    factory: async_sessionmaker[AsyncSession],
    provider: Any,
    sandbox_id: str,
    *,
    limit: int = DEFAULT_PAGE_LIMIT,
    max_pages: int = DEFAULT_MAX_PAGES,
) -> int:
    """按 id 分页拉取一个沙箱的事件;读游标/外部请求/写回分阶段进行。

    写回阶段带行锁(PG)并重新校验当前游标,避免多副本重复写审计。
    """
    if not _supports(provider):
        return 0
    total = 0
    for _ in range(max_pages):
        async with session_scope(factory) as session:
            record = await session.get(SandboxInstance, sandbox_id)
            if record is None:
                return total
            external_name = record.external_name
            cursor = _cursor(record)
        page = await provider.egress_events(external_name, since=cursor, limit=limit)
        async with session_scope(factory) as session:
            record = await session.get(
                SandboxInstance, sandbox_id, with_for_update=True
            )
            if record is None:
                return total
            written, after, has_more = await _apply_page(
                session, record, page, floor=cursor, update_cursor=True
            )
        total += written
        if after <= cursor and written == 0:
            break
        if not has_more or not _valid_events(page):
            break
    return total


async def pull_running(
    factory: async_sessionmaker[AsyncSession],
    provider: Any,
    *,
    limit: int = DEFAULT_PAGE_LIMIT,
    batch: int = DEFAULT_BATCH_SIZE,
    max_pages: int = DEFAULT_MAX_PAGES,
) -> int:
    """拉取一批运行中沙箱的事件;单个沙箱失败只告警,不影响其他沙箱。"""
    if not _supports(provider):
        return 0
    async with session_scope(factory) as session:
        records = await CrossAccountSandboxRepository(session).list_running(limit=batch)
        ids = [record.id for record in records]
    total = 0
    for sandbox_id in ids:
        try:
            total += await pull_sandbox(
                factory, provider, sandbox_id, limit=limit, max_pages=max_pages
            )
        except Exception as exc:  # noqa: BLE001 - 后台拉取失败不退出循环
            logger.warning(
                "sandbox egress pull failed",
                sandbox_id=sandbox_id,
                error=str(exc)[:200],
            )
    return total


async def pull_before_destroy(
    factory: async_sessionmaker[AsyncSession],
    provider: Any,
    sandbox_id: str,
) -> int:
    """回收器销毁运行时前尽力拉取最终事件与统计。"""
    if not _supports(provider):
        return 0
    total = 0
    try:
        total = await pull_sandbox(factory, provider, sandbox_id)
    except Exception as exc:  # noqa: BLE001 - 审计拉取失败不能阻塞回收
        logger.warning(
            "sandbox egress pull before destroy failed",
            sandbox_id=sandbox_id,
            error=str(exc)[:200],
        )
    try:
        async with session_scope(factory) as session:
            record = await session.get(
                SandboxInstance, sandbox_id, with_for_update=True
            )
            if record is not None:
                await refresh_stats(session, record, provider)
    except Exception as exc:  # noqa: BLE001 - 统计拉取失败不阻塞回收
        logger.warning(
            "sandbox egress stats before destroy failed",
            sandbox_id=sandbox_id,
            error=str(exc)[:200],
        )
    return total
