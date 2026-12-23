"""作用域 Git 仓库绑定 API:checkout、显式 sync 与查询。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from workspace_service.api.deps import (
    get_account_id,
    get_git_lease_client,
    get_sandbox_provider,
    get_session,
    get_settings,
)
from workspace_service.core.config import Settings
from workspace_service.schemas.git import GitRepoPut, GitRepoRead, GitRepoSync
from workspace_service.schemas.sandbox import MAX_SCOPE_KEY_LENGTH, SCOPE_KEY_PATTERN
from workspace_service.services import git_checkout
from workspace_service.services.git_lease import GitLeaseClient
from workspace_service.services.sandbox_provider import SandboxProvider

router = APIRouter(prefix="/git-repos", tags=["git-repos"])

DBSession = Annotated[AsyncSession, Depends(get_session)]
AccountId = Annotated[str, Depends(get_account_id)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
ProviderDep = Annotated[SandboxProvider, Depends(get_sandbox_provider)]
LeaseDep = Annotated[GitLeaseClient | None, Depends(get_git_lease_client)]


@router.put("", response_model=GitRepoRead)
async def put_git_repo(
    body: GitRepoPut,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
    provider: ProviderDep,
    lease_client: LeaseDep,
) -> GitRepoRead:
    record = await git_checkout.put_scope_repo(
        session, account_id, body, provider, settings, lease_client
    )
    return GitRepoRead.model_validate(record)


@router.post(":sync", response_model=GitRepoRead)
async def sync_git_repo(
    body: GitRepoSync,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
    provider: ProviderDep,
    lease_client: LeaseDep,
) -> GitRepoRead:
    record = await git_checkout.sync_scope_repo(
        session, account_id, body, provider, settings, lease_client
    )
    return GitRepoRead.model_validate(record)


@router.get("", response_model=list[GitRepoRead])
async def list_git_repos(
    session: DBSession,
    account_id: AccountId,
    scope_key: Annotated[
        str,
        Query(min_length=1, max_length=MAX_SCOPE_KEY_LENGTH, pattern=SCOPE_KEY_PATTERN),
    ],
) -> list[GitRepoRead]:
    records = await git_checkout.list_scope_repos(session, account_id, scope_key)
    return [GitRepoRead.model_validate(item) for item in records]
