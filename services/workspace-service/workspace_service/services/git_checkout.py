"""沙箱 Git checkout。

生产路径(``snapshot_mirror_enabled=false``):沙箱镜像自带 git,在沙箱内直接
``git init/fetch/checkout``;connector 签发的短时只读 token 只经 exec 进程环境变量
(credential helper)瞬态传入,不落文件/remote URL/argv。

本地/测试路径(``snapshot_mirror_enabled=true``):宿主机 bare mirror 拉取 → bundle
注入 → 沙箱本地 clone。
"""

from __future__ import annotations

import posixpath
import time
from contextlib import suppress
from dataclasses import replace
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import structlog
from common.errors import AppError, ConflictError, NotFoundError, UpstreamError
from sqlalchemy.ext.asyncio import AsyncSession

from workspace_service.core.config import Settings
from workspace_service.models.git import ScopeGitRepo
from workspace_service.models.sandbox import SandboxInstance
from workspace_service.repositories import SandboxRepository, ScopeGitRepoRepository
from workspace_service.schemas.git import GitRepoPut, GitRepoSync
from workspace_service.services import sandbox_audit
from workspace_service.services.git_lease import GitLease, GitLeaseClient
from workspace_service.services.sandbox_lifecycle import _ensure_usable
from workspace_service.services.workspace_snapshot_mirror import (
    ensure_mirror_repo,
    export_bundle_from_mirror,
    is_remote_allowed,
)

logger = structlog.get_logger(__name__)


class _RepoTooLarge(AppError):
    status = 413


async def _exec(
    provider: Any,
    name: str,
    argv: list[str],
    settings: Settings,
    *,
    env: dict[str, str] | None = None,
):
    return await provider.exec(
        name,
        argv,
        timeout_seconds=settings.git_checkout_timeout_seconds,
        env=env,
    )


async def _git(
    provider: Any, name: str, root: str, args: list[str], settings: Settings
):
    try:
        result = await _exec(provider, name, ["git", "-C", root, *args], settings)
    except Exception:  # noqa: BLE001
        return None
    return result if result.exit_code == 0 else None


async def _head(provider: Any, name: str, root: str, settings: Settings) -> str | None:
    result = await _git(provider, name, root, ["rev-parse", "HEAD"], settings)
    return result.stdout.strip() if result else None


async def _dirty(provider: Any, name: str, root: str, settings: Settings) -> bool:
    result = await _git(provider, name, root, ["status", "--porcelain"], settings)
    return bool(result and result.stdout.strip())


async def _has_entries(provider: Any, name: str, root: str, settings: Settings) -> bool:
    try:
        result = await _exec(
            provider,
            name,
            ["find", root, "-mindepth", "1", "-maxdepth", "1", "-print", "-quit"],
            settings,
        )
    except Exception:  # noqa: BLE001
        return False
    return result.exit_code == 0 and bool(result.stdout.strip())


async def _ensure_parent(provider: Any, name: str, root: str, settings: Settings):
    parent = posixpath.dirname(root)
    if parent and parent not in ("/", "/workspace"):
        await _exec(provider, name, ["mkdir", "-p", parent], settings)


async def _remove_temp(provider: Any, name: str, path: str) -> None:
    with suppress(Exception):
        await provider.exec(name, ["rm", "-f", "--", path])


def _validate_lease(lease: GitLease) -> None:
    if not is_remote_allowed(lease.remote_url):
        raise AppError("workspace.repo_remote_invalid", "仓库地址不在允许范围")
    if lease.password and urlsplit(lease.remote_url).scheme.lower() != "https":
        raise AppError(
            "workspace.repo_remote_insecure", "带凭据的仓库地址必须使用 HTTPS"
        )


async def _make_bundle(account_id: str, lease: GitLease, settings: Settings) -> bytes:
    mirror = await ensure_mirror_repo(
        account_id,
        lease.remote_url,
        commit=lease.resolved_commit,
        branch=lease.branch,
        settings=settings,
        username=lease.username,
        password=lease.password,
        fetch_refs=list(lease.fetch_refs),
    )
    if mirror is None:
        raise UpstreamError("workspace.repo_fetch_failed", "仓库拉取失败")
    data = await export_bundle_from_mirror(
        mirror, lease.resolved_commit, settings=settings
    )
    if not data:
        raise UpstreamError("workspace.repo_bundle_failed", "仓库 bundle 生成失败")
    if len(data) > settings.git_bundle_max_bytes:
        raise _RepoTooLarge(
            "workspace.repo_too_large",
            "仓库 bundle 超过大小上限",
            details={"size_bytes": len(data), "limit": settings.git_bundle_max_bytes},
        )
    return data


def _branch_ok(branch: str | None) -> bool:
    if not branch or len(branch) > 200 or branch.startswith("-"):
        return False
    if ".." in branch or branch.endswith("/") or branch.startswith("/"):
        return False
    return all(ch.isalnum() or ch in "._/-" for ch in branch)


async def _checkout_commit(
    provider: Any,
    name: str,
    root: str,
    commit: str,
    branch: str | None,
    settings: Settings,
):
    if _branch_ok(branch):
        argv = ["git", "-C", root, "checkout", "-B", str(branch), commit]
    else:
        argv = ["git", "-C", root, "checkout", "--detach", commit]
    result = await _exec(provider, name, argv, settings)
    if result.exit_code != 0:
        raise UpstreamError("workspace.repo_checkout_failed", "仓库 checkout 失败")


async def _configure_repo(
    provider: Any, name: str, root: str, remote_url: str, settings: Settings
) -> None:
    for argv in (
        ["config", "core.hooksPath", "/dev/null"],
        ["config", "user.name", "Beauty Agent"],
        ["config", "user.email", "agent@beautymoon.local"],
    ):
        await _git(provider, name, root, argv, settings)
    remote = await _git(
        provider, name, root, ["remote", "set-url", "origin", remote_url], settings
    )
    if remote is None:
        await _git(
            provider, name, root, ["remote", "add", "origin", remote_url], settings
        )


#: 通过环境变量读取短时凭据的 git credential helper;argv 里不出现 token。
_CREDENTIAL_HELPER = (
    '!f() { echo username="$BEAUTY_GIT_USER"; '
    'echo "password=$BEAUTY_GIT_PASSWORD"; }; f'
)


def _credential_args() -> list[str]:
    return [
        "-c",
        "credential.helper=",
        "-c",
        f"credential.helper={_CREDENTIAL_HELPER}",
    ]


def _credential_env(lease: GitLease) -> dict[str, str]:
    """凭据只进 exec 的进程环境(沙箱内瞬态),不落文件/remote URL/argv。"""
    return {
        "GIT_TERMINAL_PROMPT": "0",
        "BEAUTY_GIT_USER": lease.username or "x-access-token",
        "BEAUTY_GIT_PASSWORD": lease.password,
    }


async def _fetch_from_remote(
    provider: Any,
    name: str,
    root: str,
    lease: GitLease,
    settings: Settings,
) -> bool:
    """在沙箱内用 git 拉取 lease 指定的 refs;凭据经 credential helper 环境变量传入。"""
    env = _credential_env(lease)
    specs = [spec for spec in lease.fetch_refs if spec]
    specs.append(lease.resolved_commit)
    for spec in dict.fromkeys(specs):
        result = await _exec(
            provider,
            name,
            [
                "git",
                "-C",
                root,
                *_credential_args(),
                "fetch",
                "--no-tags",
                "--force",
                "origin",
                spec,
            ],
            settings,
            env=env,
        )
        if result.exit_code != 0:
            continue
        exists = await _git(
            provider,
            name,
            root,
            ["cat-file", "-e", f"{lease.resolved_commit}^{{commit}}"],
            settings,
        )
        if exists is not None:
            return True
    return False


async def _materialize_from_remote(
    provider: Any,
    name: str,
    root: str,
    lease: GitLease,
    settings: Settings,
) -> tuple[bool, int]:
    """沙箱内直接 clone/fetch:控制面不运行 git,镜像也无需带 git。"""
    await _ensure_parent(provider, name, root, settings)
    init = await _exec(provider, name, ["git", "init", "-q", root], settings)
    if init.exit_code != 0:
        raise UpstreamError("workspace.repo_checkout_failed", "仓库初始化失败")
    await _configure_repo(provider, name, root, lease.remote_url, settings)
    if not await _fetch_from_remote(provider, name, root, lease, settings):
        raise UpstreamError("workspace.repo_fetch_failed", "仓库拉取失败")
    await _checkout_commit(
        provider, name, root, lease.resolved_commit, lease.branch, settings
    )
    await _configure_repo(provider, name, root, lease.remote_url, settings)
    return False, 0


async def _materialize(
    sandbox: SandboxInstance,
    provider: Any,
    settings: Settings,
    account_id: str,
    root: str,
    lease: GitLease,
) -> tuple[bool, int]:
    _validate_lease(lease)
    name = sandbox.external_name
    head = await _head(provider, name, root, settings)
    if head:
        if head == lease.resolved_commit:
            return True, 0
        if await _dirty(provider, name, root, settings):
            raise ConflictError("workspace.repo_dirty", "仓库有未提交修改")
    elif await _has_entries(provider, name, root, settings):
        raise ConflictError("workspace.repo_path_conflict", "目标路径不是空目录")
    if not settings.snapshot_mirror_enabled:
        if getattr(sandbox, "network", None) == "deny":
            raise UpstreamError(
                "workspace.repo_fetch_failed",
                "沙箱网络为 deny,无法在沙箱内拉取仓库;需 allowlist 放行 GitHub",
            )
        return await _materialize_from_remote(provider, name, root, lease, settings)
    data = await _make_bundle(account_id, lease, settings)
    temp = f"/workspace/.beauty-checkout-{uuid4().hex}.bundle"
    try:
        await provider.write_file(name, temp, data)
    except Exception as exc:  # noqa: BLE001
        raise UpstreamError(
            "workspace.repo_transfer_failed", "bundle 写入沙箱失败"
        ) from exc
    try:
        if not head:
            await _ensure_parent(provider, name, root, settings)
            init = await _exec(provider, name, ["git", "init", "-q", root], settings)
            if init.exit_code != 0:
                raise UpstreamError("workspace.repo_checkout_failed", "仓库初始化失败")
        fetched = await _exec(
            provider,
            name,
            [
                "git",
                "-C",
                root,
                "fetch",
                "--no-tags",
                temp,
                "+refs/*:refs/beauty/import/*",
            ],
            settings,
        )
        if fetched.exit_code != 0:
            raise UpstreamError("workspace.repo_checkout_failed", "bundle 导入失败")
        exists = await _git(
            provider,
            name,
            root,
            ["cat-file", "-e", f"{lease.resolved_commit}^{{commit}}"],
            settings,
        )
        if exists is None:
            raise UpstreamError("workspace.repo_checkout_failed", "提交不在 bundle 中")
        await _checkout_commit(
            provider, name, root, lease.resolved_commit, lease.branch, settings
        )
        await _configure_repo(provider, name, root, lease.remote_url, settings)
        return False, len(data)
    finally:
        await _remove_temp(provider, name, temp)


async def _scope_sandbox(
    session: AsyncSession, account_id: str, scope_key: str, provider: Any
) -> SandboxInstance:
    stmt = SandboxRepository(session).scoped(
        account_id, SandboxInstance.scope_key == scope_key
    )
    sandbox = await session.scalar(
        stmt.order_by(SandboxInstance.created_at.desc()).limit(1)
    )
    if sandbox is None:
        raise NotFoundError("sandbox.not_found", "该会话还没有沙箱")
    await _ensure_usable(session, sandbox, provider)
    return sandbox


def _apply_binding(
    record: ScopeGitRepo,
    sandbox: SandboxInstance,
    lease: GitLease,
    requested_ref: str | None,
    size_bytes: int,
) -> None:
    record.workspace_id = sandbox.workspace_id
    record.provider = lease.provider
    record.repository = lease.repository
    record.remote_url = lease.remote_url
    record.requested_ref = requested_ref or lease.branch
    record.resolved_commit = lease.resolved_commit
    record.branch = lease.branch
    record.base_commit = lease.base_commit or lease.resolved_commit
    record.status = "ready"
    record.size_bytes = size_bytes
    record.last_error = None


async def put_scope_repo(
    session: AsyncSession,
    account_id: str,
    data: GitRepoPut,
    provider: Any,
    settings: Settings,
    lease_client: GitLeaseClient | None,
) -> ScopeGitRepo:
    if lease_client is None:
        raise UpstreamError("connector.client_unavailable", "Git 租约客户端未配置")
    sandbox = await _scope_sandbox(session, account_id, data.scope_key, provider)
    started = time.monotonic()
    lease = await lease_client.lease(
        account_id,
        provider=data.provider,
        repository=data.repository,
        ref=data.ref,
        ttl_seconds=settings.git_lease_ttl_seconds,
    )
    repo_repo = ScopeGitRepoRepository(session)
    existing = await repo_repo.find_by_scope_path(account_id, data.scope_key, data.path)
    record = existing or ScopeGitRepo(
        id=uuid4().hex,
        account_id=account_id,
        scope_key=data.scope_key,
        path=data.path,
    )
    already, size = await _materialize(
        sandbox, provider, settings, account_id, data.path, lease
    )
    _apply_binding(record, sandbox, lease, data.ref, size)
    if existing is None:
        await repo_repo.add(record)
    else:
        await session.flush()
    await sandbox_audit.record(
        session,
        account_id=account_id,
        action="sandbox.git.checkout",
        sandbox_id=sandbox.id,
        workspace_id=sandbox.workspace_id,
        run_id=sandbox.run_id,
        duration_ms=int((time.monotonic() - started) * 1000),
        detail={
            "repository": lease.repository,
            "requested_ref": record.requested_ref,
            "resolved_commit": lease.resolved_commit,
            "path": data.path,
            "bundle_bytes": size,
            "already_present": already,
        },
    )
    return record


async def sync_scope_repo(
    session: AsyncSession,
    account_id: str,
    data: GitRepoSync,
    provider: Any,
    settings: Settings,
    lease_client: GitLeaseClient | None,
) -> ScopeGitRepo:
    if lease_client is None:
        raise UpstreamError("connector.client_unavailable", "Git 租约客户端未配置")
    repo_repo = ScopeGitRepoRepository(session)
    existing = await repo_repo.find_by_scope_path(account_id, data.scope_key, data.path)
    if existing is None:
        raise NotFoundError("workspace.git_repo_not_found", "该路径还没有仓库绑定")
    sandbox = await _scope_sandbox(session, account_id, data.scope_key, provider)
    started = time.monotonic()
    target_ref = data.ref or existing.requested_ref
    lease = await lease_client.lease(
        account_id,
        provider=existing.provider,
        repository=existing.repository,
        ref=target_ref,
        ttl_seconds=settings.git_lease_ttl_seconds,
    )
    already, size = await _materialize(
        sandbox, provider, settings, account_id, data.path, lease
    )
    _apply_binding(existing, sandbox, lease, target_ref, size)
    await session.flush()
    await sandbox_audit.record(
        session,
        account_id=account_id,
        action="sandbox.git.sync",
        sandbox_id=sandbox.id,
        workspace_id=sandbox.workspace_id,
        run_id=sandbox.run_id,
        duration_ms=int((time.monotonic() - started) * 1000),
        detail={
            "repository": lease.repository,
            "resolved_commit": lease.resolved_commit,
            "path": data.path,
            "bundle_bytes": size,
            "already_present": already,
        },
    )
    return existing


async def list_scope_repos(
    session: AsyncSession, account_id: str, scope_key: str
) -> list[ScopeGitRepo]:
    return await ScopeGitRepoRepository(session).list_by_scope(account_id, scope_key)


async def reconcile_scope_repos(
    session: AsyncSession,
    account_id: str,
    scope_key: str,
    sandbox: SandboxInstance,
    provider: Any,
    settings: Settings,
    lease_client: GitLeaseClient | None,
) -> list[str]:
    repos = await list_scope_repos(session, account_id, scope_key)
    if not repos:
        return []
    if lease_client is None:
        return ["repo_lease_client_missing"]
    warnings: list[str] = []
    for record in repos:
        try:
            head = await _head(provider, sandbox.external_name, record.path, settings)
            if head == record.resolved_commit:
                continue
            lease = await lease_client.lease(
                account_id,
                provider=record.provider,
                repository=record.repository,
                ref=record.requested_ref,
                ttl_seconds=settings.git_lease_ttl_seconds,
            )
            lease = replace(
                lease,
                resolved_commit=record.resolved_commit,
                branch=record.branch,
                base_commit=record.base_commit,
                fetch_refs=(*lease.fetch_refs, record.resolved_commit),
            )
            already, size = await _materialize(
                sandbox, provider, settings, account_id, record.path, lease
            )
            _apply_binding(record, sandbox, lease, record.requested_ref, size)
            await session.flush()
        except Exception as exc:  # noqa: BLE001
            record.status = "failed"
            record.last_error = str(exc)[:500]
            await session.flush()
            warnings.append(f"repo_reconcile_failed:{record.path}:{type(exc).__name__}")
            logger.warning(
                "workspace repo reconcile failed",
                scope_key=scope_key,
                path=record.path,
                error=str(exc)[:200],
            )
    return warnings
