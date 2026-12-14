"""会话工作区快照端点:checkpoint 与查询(恢复由 ensure 内部自动执行)。"""

from __future__ import annotations

from typing import Annotated

from common.artifacts import ArtifactStore
from common.errors import NotFoundError
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from workspace_service.api.deps import (
    get_account_id,
    get_artifact_store,
    get_sandbox_provider,
    get_session,
    get_settings,
)
from workspace_service.core.config import Settings
from workspace_service.repositories import WorkspaceSnapshotRepository
from workspace_service.schemas.sandbox import (
    MAX_SCOPE_KEY_LENGTH,
    SCOPE_KEY_PATTERN,
)
from workspace_service.schemas.snapshot import (
    WorkspaceSnapshotCheckpoint,
    WorkspaceSnapshotRead,
)
from workspace_service.services import workspace_snapshots as snapshots_service
from workspace_service.services.sandbox_provider import SandboxProvider

router = APIRouter(prefix="/workspace-snapshots", tags=["workspace-snapshots"])

DBSession = Annotated[AsyncSession, Depends(get_session)]
AccountId = Annotated[str, Depends(get_account_id)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
ProviderDep = Annotated[SandboxProvider, Depends(get_sandbox_provider)]
StoreDep = Annotated[ArtifactStore | None, Depends(get_artifact_store)]


@router.post(":checkpoint", response_model=WorkspaceSnapshotRead)
async def checkpoint_workspace(
    body: WorkspaceSnapshotCheckpoint,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
    provider: ProviderDep,
    store: StoreDep,
) -> WorkspaceSnapshotRead:
    """把当前 scope 对应沙箱的工作区打包成最新快照。"""
    record = await snapshots_service.checkpoint_workspace_snapshot(
        session,
        account_id,
        body.scope_key,
        provider=provider,
        store=store,
        settings=settings,
        run_id=body.run_id,
        workspace_id=body.workspace_id,
    )
    return WorkspaceSnapshotRead.model_validate(record)


@router.get("", response_model=WorkspaceSnapshotRead)
async def get_workspace_snapshot(
    session: DBSession,
    account_id: AccountId,
    scope_key: Annotated[
        str,
        Query(min_length=1, max_length=MAX_SCOPE_KEY_LENGTH, pattern=SCOPE_KEY_PATTERN),
    ],
) -> WorkspaceSnapshotRead:
    """读最新快照元数据(不含归档字节)。"""
    record = await WorkspaceSnapshotRepository(session).find_by_scope(
        account_id, scope_key
    )
    if record is None:
        raise NotFoundError(
            "snapshot.not_found",
            "该会话还没有工作区快照",
            details={"scope_key": scope_key},
        )
    return WorkspaceSnapshotRead.model_validate(record)
