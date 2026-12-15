"""快照生命周期清理:工作区删除级联、保留期与孤儿清理。"""

from __future__ import annotations

from datetime import UTC, datetime

from common.artifacts import ArtifactStore
from sqlalchemy.ext.asyncio import AsyncSession

from workspace_service.models.snapshot import WorkspaceSnapshot
from workspace_service.repositories import (
    CrossAccountWorkspaceSnapshotRepository,
    WorkspaceSnapshotRepository,
)
from workspace_service.services.workspace_snapshots_common import (
    _delete_snapshot_objects,
)

__all__ = [
    "delete_workspace_snapshots",
    "purge_expired_snapshots",
    "purge_orphan_snapshots",
]


async def delete_workspace_snapshots(
    session: AsyncSession,
    account_id: str,
    workspace_id: str,
    store: ArtifactStore | None,
) -> int:
    """删除工作区关联的快照(对象 + 行),供 delete_workspace 级联调用。

    快照的 workspace_id 是弱引用(可空):只清归属该工作区的行;scope_key 维度
    的会话快照由保留期 sweeper 清理。
    """
    repo = WorkspaceSnapshotRepository(session)
    rows = await repo.list_scoped(
        account_id, WorkspaceSnapshot.workspace_id == workspace_id
    )
    if not rows:
        return 0
    await _delete_snapshot_objects(session, rows, store, reason="workspace_deleted")
    return await repo.delete_where(
        account_id, WorkspaceSnapshot.workspace_id == workspace_id
    )


async def purge_expired_snapshots(
    session: AsyncSession,
    store: ArtifactStore | None,
    *,
    retention_days: int,
    now: datetime | None = None,
    limit: int = 100,
    dry_run: bool = False,
) -> int:
    """清理超过保留期的快照(行 + 对象);返回删除或 dry-run 命中数量。"""
    if retention_days <= 0:
        return 0
    moment = now or datetime.now(UTC)
    repo = CrossAccountWorkspaceSnapshotRepository(session)
    if dry_run:
        return await repo.count_expired(moment, retention_days=retention_days)
    removed = 0
    while True:
        rows = await repo.list_expired(
            moment, retention_days=retention_days, limit=limit
        )
        if not rows:
            break
        await _delete_snapshot_objects(session, rows, store, reason="expired")
        await repo.delete_ids([row.id for row in rows])
        removed += len(rows)
        if len(rows) < limit:
            break
    await session.flush()
    return removed


async def purge_orphan_snapshots(
    session: AsyncSession,
    store: ArtifactStore | None,
    *,
    limit: int = 100,
    dry_run: bool = False,
) -> int:
    """清理 workspace_id 指向已删除工作区的历史孤儿快照。"""
    repo = CrossAccountWorkspaceSnapshotRepository(session)
    if dry_run:
        return await repo.count_orphans()
    removed = 0
    while True:
        rows = await repo.list_orphans(limit=limit)
        if not rows:
            break
        await _delete_snapshot_objects(session, rows, store, reason="workspace_missing")
        await repo.delete_ids([row.id for row in rows])
        removed += len(rows)
        if len(rows) < limit:
            break
    await session.flush()
    return removed
