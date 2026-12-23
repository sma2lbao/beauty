"""沙箱端点:创建/幂等 ensure/查询/列表/执行/文件读写/目录树/续期/删除。

持久 shell 会话在 `sandbox_sessions.py`(同 `/v1/sandboxes` 前缀)。

(§7 阶段 B / P1)
"""

from __future__ import annotations

import base64
from pathlib import PurePosixPath
from time import perf_counter
from typing import Annotated, Any

from common.artifacts import ArtifactStore
from common.errors import NotFoundError
from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from workspace_service.api.deps import (
    get_account_id,
    get_artifact_store,
    get_git_lease_client,
    get_sandbox_provider,
    get_session,
    get_settings,
    get_shell_sessions,
)
from workspace_service.core.config import Settings
from workspace_service.schemas.sandbox import (
    MAX_MANIFEST_DEPTH,
    MAX_MANIFEST_ENTRIES,
    MAX_PATH_LENGTH,
    MAX_SCOPE_KEY_LENGTH,
    MAX_TREE_DEPTH,
    WORKSPACE_ROOT,
    SandboxCreate,
    SandboxEnsure,
    SandboxEnsureRead,
    SandboxExecRead,
    SandboxExecRequest,
    SandboxFileEntry,
    SandboxFileKind,
    SandboxFileRead,
    SandboxFileWrite,
    SandboxManifestRead,
    SandboxRead,
    SandboxTreeRead,
)
from workspace_service.services import git_checkout, sandbox_audit, workspace_snapshots
from workspace_service.services import sandbox as sandbox_service
from workspace_service.services.git_lease import GitLeaseClient
from workspace_service.services.sandbox_provider import SandboxProvider
from workspace_service.services.shell_sessions import ShellSessionManager

router = APIRouter(prefix="/sandboxes", tags=["sandboxes"])

DBSession = Annotated[AsyncSession, Depends(get_session)]
AccountId = Annotated[str, Depends(get_account_id)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
ProviderDep = Annotated[SandboxProvider, Depends(get_sandbox_provider)]
StoreDep = Annotated[ArtifactStore | None, Depends(get_artifact_store)]
ShellSessionsDep = Annotated[ShellSessionManager, Depends(get_shell_sessions)]
LeaseDep = Annotated[GitLeaseClient | None, Depends(get_git_lease_client)]


def _error_code(exc: BaseException) -> str:
    """审计里的稳定错误码;非 AppError 也落一个可检索的兜底值。"""
    code = getattr(exc, "code", None)
    return str(code) if code else "sandbox.unknown"


def _exc_sandbox_id(exc: BaseException) -> str | None:
    """从异常 details 里取沙箱 id(创建失败时服务层会补上)。"""
    details = getattr(exc, "details", None)
    if not isinstance(details, dict):
        return None
    value = details.get("sandbox_id")
    return str(value) if value else None


async def _audit_failure(
    request: Request,
    *,
    account_id: str,
    action: str,
    detail: dict[str, Any],
    sandbox_id: str | None = None,
    duration_ms: int | None = None,
) -> None:
    """失败动作独立短事务写审计(业务事务即将回滚)。"""
    await sandbox_audit.record_isolated(
        request.app.state.session_factory,
        account_id=account_id,
        action=action,
        sandbox_id=sandbox_id,
        duration_ms=duration_ms,
        detail=detail,
    )


_TREE_KINDS: dict[str, SandboxFileKind] = {
    "file": "file",
    "dir": "dir",
    "symlink": "symlink",
    "other": "other",
}


def _entry_of(
    path: str, kind: str, size: int, modified: float | None
) -> SandboxFileEntry:
    """provider 的 FileEntry → 契约条目;name 取路径尾段,未知 kind 归 other。"""
    return SandboxFileEntry(
        path=path,
        name=PurePosixPath(path).name,
        kind=_TREE_KINDS.get(kind, "other"),
        size_bytes=size,
        modified=modified,
    )


@router.post("", response_model=SandboxRead, status_code=status.HTTP_201_CREATED)
async def create_sandbox(
    body: SandboxCreate,
    request: Request,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
    provider: ProviderDep,
) -> SandboxRead:
    """创建沙箱:先落库(creating),再拉起运行时;失败保留 failed 记录。"""
    try:
        record = await sandbox_service.create_sandbox(
            session, account_id, body, provider, settings
        )
    except Exception as exc:
        await _audit_failure(
            request,
            account_id=account_id,
            action="sandbox.create",
            sandbox_id=_exc_sandbox_id(exc),
            detail={
                "kind": body.kind,
                "image": body.image,
                "network": body.network,
                "error_code": _error_code(exc),
            },
        )
        raise
    await sandbox_audit.record(
        session,
        account_id=account_id,
        action="sandbox.create",
        sandbox_id=record.id,
        workspace_id=record.workspace_id,
        run_id=record.run_id,
        detail=sandbox_audit.create_detail(record),
    )
    return SandboxRead.model_validate(record)


@router.post(":ensure", response_model=SandboxEnsureRead)
async def ensure_sandbox(
    body: SandboxEnsure,
    request: Request,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
    provider: ProviderDep,
    store: StoreDep,
    lease_client: LeaseDep,
    response: Response,
) -> SandboxEnsureRead:
    """幂等 get-or-create:同 (account_id, scope_key) 只有一个沙箱。

    新建运行时返回 201,复用现有沙箱返回 200(响应体结构一致)。
    """
    try:
        record, created = await sandbox_service.ensure_sandbox(
            session,
            account_id,
            scope_key=body.scope_key,
            spec=body,
            provider=provider,
            settings=settings,
        )
    except Exception as exc:
        await _audit_failure(
            request,
            account_id=account_id,
            action="sandbox.create",
            sandbox_id=_exc_sandbox_id(exc),
            detail={
                "kind": body.kind,
                "scope_key": body.scope_key,
                "error_code": _error_code(exc),
            },
        )
        raise
    if created:
        # 新建/重建 runtime:把该 scope 的最新工作区快照恢复到空 /workspace。
        # 恢复失败只告警、不影响沙箱创建(沙箱仍可直接使用)。
        warnings = await workspace_snapshots.restore_workspace_snapshot(
            session,
            account_id,
            body.scope_key,
            record,
            provider=provider,
            store=store,
            settings=settings,
        )
        warnings += await git_checkout.reconcile_scope_repos(
            session,
            account_id,
            body.scope_key,
            record,
            provider,
            settings,
            lease_client,
        )
        await sandbox_audit.record(
            session,
            account_id=account_id,
            action="sandbox.create",
            sandbox_id=record.id,
            workspace_id=record.workspace_id,
            run_id=record.run_id,
            detail={
                **sandbox_audit.create_detail(record, scope_key=body.scope_key),
                "restore_warnings": warnings[:20],
            },
        )
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return SandboxEnsureRead(
        sandbox=SandboxRead.model_validate(record), created=created
    )


@router.get("", response_model=list[SandboxRead])
async def list_sandboxes(
    session: DBSession,
    account_id: AccountId,
    scope_key: Annotated[
        str | None, Query(min_length=1, max_length=MAX_SCOPE_KEY_LENGTH)
    ] = None,
) -> list[SandboxRead]:
    """沙箱列表(仅本账号,新建在前);scope_key 精确过滤到某个会话/run。"""
    records = await sandbox_service.list_sandboxes(
        session, account_id, scope_key=scope_key
    )
    return [SandboxRead.model_validate(record) for record in records]


@router.get("/{sandbox_id}", response_model=SandboxRead)
async def get_sandbox(
    sandbox_id: str, session: DBSession, account_id: AccountId
) -> SandboxRead:
    """沙箱详情(仅本账号可见,跨账号一律 404)。"""
    record = await sandbox_service.require_sandbox(session, account_id, sandbox_id)
    return SandboxRead.model_validate(record)


@router.post("/{sandbox_id}/exec", response_model=SandboxExecRead)
async def exec_sandbox(
    sandbox_id: str,
    body: SandboxExecRequest,
    request: Request,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
    provider: ProviderDep,
) -> SandboxExecRead:
    """在沙箱内执行命令;成功后滑动续期。"""
    started = perf_counter()
    try:
        result = await sandbox_service.exec_sandbox(
            session, account_id, sandbox_id, body, provider, settings
        )
    except NotFoundError:
        # 目标不存在:没有可追溯的沙箱动作,不写审计(避免扫描噪声)
        raise
    except Exception as exc:
        await _audit_failure(
            request,
            account_id=account_id,
            action="sandbox.exec",
            sandbox_id=sandbox_id,
            duration_ms=int((perf_counter() - started) * 1000),
            detail=sandbox_audit.exec_detail(
                list(body.argv),
                cwd=body.cwd,
                env=dict(body.env),
                error_code=_error_code(exc),
            ),
        )
        raise
    await sandbox_audit.record(
        session,
        account_id=account_id,
        action="sandbox.exec",
        sandbox_id=sandbox_id,
        duration_ms=result.duration_ms,
        detail=sandbox_audit.exec_detail(
            list(body.argv),
            cwd=body.cwd,
            env=dict(body.env),
            exit_code=result.exit_code,
            truncated=result.truncated,
        ),
    )
    return SandboxExecRead(
        exit_code=result.exit_code,
        stdout=result.stdout,
        stderr=result.stderr,
        duration_ms=result.duration_ms,
        truncated=result.truncated,
    )


@router.put("/{sandbox_id}/files", status_code=status.HTTP_204_NO_CONTENT)
async def write_sandbox_file(
    sandbox_id: str,
    body: SandboxFileWrite,
    session: DBSession,
    account_id: AccountId,
    provider: ProviderDep,
) -> Response:
    """写文件:路径必须落在 /workspace 下,内容用 Base64。"""
    await sandbox_service.write_file(session, account_id, sandbox_id, body, provider)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{sandbox_id}/files", response_model=SandboxFileRead)
async def read_sandbox_file(
    sandbox_id: str,
    path: Annotated[str, Query(min_length=1, max_length=MAX_PATH_LENGTH)],
    session: DBSession,
    account_id: AccountId,
    provider: ProviderDep,
) -> SandboxFileRead:
    """读文件:返回 Base64 内容与解码后的字节数。"""
    data = await sandbox_service.read_file(
        session, account_id, sandbox_id, path, provider
    )
    return SandboxFileRead(
        path=path,
        content_base64=base64.b64encode(data).decode("ascii"),
        size_bytes=len(data),
    )


@router.get("/{sandbox_id}/tree", response_model=SandboxTreeRead)
async def list_sandbox_tree(
    sandbox_id: str,
    session: DBSession,
    account_id: AccountId,
    provider: ProviderDep,
    path: Annotated[
        str, Query(min_length=1, max_length=MAX_PATH_LENGTH)
    ] = WORKSPACE_ROOT,
    depth: Annotated[int, Query(ge=1, le=MAX_TREE_DEPTH)] = 1,
) -> SandboxTreeRead:
    """列沙箱目录树:/workspace 下的扁平条目列表,超上限时 truncated=true。"""
    entries, truncated = await sandbox_service.list_tree(
        session, account_id, sandbox_id, path, depth, provider
    )
    return SandboxTreeRead(
        path=path,
        entries=[
            _entry_of(item.path, item.kind, item.size, item.modified)
            for item in entries
        ],
        truncated=truncated,
    )


@router.get("/{sandbox_id}/manifest", response_model=SandboxManifestRead)
async def manifest_sandbox_files(
    sandbox_id: str,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
    provider: ProviderDep,
    path: Annotated[
        str, Query(min_length=1, max_length=MAX_PATH_LENGTH)
    ] = WORKSPACE_ROOT,
    depth: Annotated[int, Query(ge=1, le=MAX_MANIFEST_DEPTH)] = MAX_MANIFEST_DEPTH,
    max_entries: Annotated[
        int, Query(ge=1, le=MAX_MANIFEST_ENTRIES)
    ] = MAX_MANIFEST_ENTRIES,
) -> SandboxManifestRead:
    """工作区清单:跳过依赖/构建目录,供快照基线与交付物回收使用。"""
    entries, truncated = await sandbox_service.manifest_sandbox(
        session,
        account_id,
        sandbox_id,
        path,
        depth,
        max_entries,
        provider,
        settings,
    )
    return SandboxManifestRead(
        path=path,
        entries=[
            _entry_of(item.path, item.kind, item.size, item.modified)
            for item in entries
        ],
        truncated=truncated,
    )


@router.post("/{sandbox_id}/touch", response_model=SandboxRead)
async def touch_sandbox(
    sandbox_id: str,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
    provider: ProviderDep,
) -> SandboxRead:
    """显式续期(滑动 TTL,上限 sandbox_max_ttl_seconds)。"""
    record = await sandbox_service.touch_sandbox(
        session, account_id, sandbox_id, provider, settings
    )
    return SandboxRead.model_validate(record)


@router.delete("/{sandbox_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_sandbox(
    sandbox_id: str,
    request: Request,
    session: DBSession,
    account_id: AccountId,
    provider: ProviderDep,
    shell_sessions: ShellSessionsDep,
) -> Response:
    """删除沙箱:先销毁运行时,再删记录,并关闭其全部 shell 会话。"""
    try:
        record = await sandbox_service.destroy_sandbox(
            session, account_id, sandbox_id, provider
        )
    except NotFoundError:
        await shell_sessions.close_sandbox(account_id, sandbox_id)
        raise
    except Exception as exc:
        await _audit_failure(
            request,
            account_id=account_id,
            action="sandbox.destroy",
            sandbox_id=sandbox_id,
            detail={"error_code": _error_code(exc)},
        )
        raise
    await sandbox_audit.record(
        session,
        account_id=account_id,
        action="sandbox.destroy",
        sandbox_id=record.id,
        workspace_id=record.workspace_id,
        run_id=record.run_id,
        detail={"external_name": record.external_name, "status": record.status},
    )
    await shell_sessions.close_sandbox(account_id, sandbox_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
