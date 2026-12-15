"""会话工作区快照:checkpoint 打包/入库与 ensure 恢复。

- archive:非 Git 工作区整目录 tar.gz(跳过依赖/构建目录);
- git_overlay:检测到 Git 仓库时只存仓库元数据(remote/commit/branch/base)+
  脏文件/未跟踪文件与仓库外文件;本地提交/无 base 仓库生成 bundle 存对象
  存储恢复顺序为:宿主机 bare mirror → 对象存储 bundle → 远端 clone;
- 快照按 (account_id, scope_key) 唯一,内容走 ArtifactStore(database 后端存
  content_bytes);沙箱重建时 restore 失败只告警、不阻塞沙箱创建。
"""

from __future__ import annotations

import hashlib
import io
import posixpath
import re
import tarfile
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import structlog
from common.artifacts import DATABASE_BACKEND, ArtifactStore
from common.errors import AppError, NotFoundError
from sqlalchemy.ext.asyncio import AsyncSession

from workspace_service.core.config import Settings
from workspace_service.models.sandbox import SandboxInstance
from workspace_service.models.snapshot import WorkspaceSnapshot
from workspace_service.repositories import (
    CrossAccountWorkspaceSnapshotRepository,
    SandboxRepository,
    WorkspaceSnapshotRepository,
)
from workspace_service.services.sandbox_lifecycle import _ensure_usable
from workspace_service.services.workspace_snapshot_git import (
    WORKSPACE_ROOT,
    _detect_repos,
    _repo_meta,
    _safe_rel,
    _under,
)
from workspace_service.services.workspace_snapshot_mirror import (
    ensure_mirror_repo,
    export_bundle_from_mirror,
)

logger = structlog.get_logger(__name__)

_BUNDLE_REV_RE = re.compile(r"^[0-9a-fA-F]{4,64}$")


def _append_warning(warnings: list[str], warning: str) -> None:
    if warning not in warnings:
        warnings.append(warning)


def _ignore_dirs(settings: Settings) -> frozenset[str]:
    return frozenset(
        item.strip()
        for item in settings.sandbox_manifest_ignore_dirs.split(",")
        if item.strip()
    )


def _tar_add(tar: tarfile.TarFile, arcname: str, data: bytes) -> None:
    info = tarfile.TarInfo(name=arcname)
    info.size = len(data)
    info.mtime = 0
    info.mode = 0o644
    tar.addfile(info, io.BytesIO(data))


async def _delete_object_quietly(
    store: ArtifactStore | None,
    object_key: str | None,
    *,
    snapshot_id: str,
    reason: str,
) -> None:
    """删除快照对象;失败只记 warning(对象清理不阻塞主流程)。"""
    if store is None or not object_key:
        return
    try:
        await store.delete(object_key)
    except Exception as exc:  # noqa: BLE001 - 对象删除失败不阻塞行操作
        logger.warning(
            "workspace snapshot object delete failed",
            snapshot_id=snapshot_id,
            object_key=object_key,
            reason=reason,
            error=str(exc),
        )


def _snapshot_object_keys(snapshot: WorkspaceSnapshot) -> set[str]:
    """一个快照引用的所有对象键:归档本体 + 各仓库 bundle。"""
    keys: set[str] = set()
    if snapshot.object_key:
        keys.add(snapshot.object_key)
    for item in snapshot.repos or []:
        if isinstance(item, dict) and item.get("bundle_key"):
            keys.add(str(item["bundle_key"]))
    return keys


async def _delete_snapshot_objects(
    session: AsyncSession,
    snapshots: list[WorkspaceSnapshot],
    store: ArtifactStore | None,
    *,
    reason: str,
) -> None:
    """删除一批快照引用的对象,但跳过仍被其它快照引用的共享 bundle。"""
    if store is None or not snapshots:
        return
    repo = WorkspaceSnapshotRepository(session)
    exclude_ids = [snapshot.id for snapshot in snapshots]
    handled: set[str] = set()
    for snapshot in snapshots:
        for key in sorted(_snapshot_object_keys(snapshot)):
            if key in handled:
                continue
            handled.add(key)
            if await repo.is_object_key_referenced(
                snapshot.account_id, key, exclude_ids=exclude_ids
            ):
                continue
            await _delete_object_quietly(
                store,
                key,
                snapshot_id=snapshot.id,
                reason=reason,
            )


async def _read_file(provider: Any, sandbox_name: str, path: str) -> bytes | None:
    try:
        return await provider.read_file(sandbox_name, path)
    except NotFoundError:
        return None
    except AppError as exc:
        if exc.code == "sandbox.file_not_found":
            return None
        raise


def _repo_head(repo: dict[str, Any]) -> str:
    return str(repo.get("head_commit") or repo.get("commit") or "").strip()


def _repo_base(repo: dict[str, Any]) -> str | None:
    text = str(repo.get("base_commit") or "").strip()
    return text or None


def _needs_repo_bundle(repo: dict[str, Any]) -> bool:
    head = _repo_head(repo)
    if not head:
        return False
    base = _repo_base(repo)
    if not base:
        return True
    return head != base


def _bundle_object_key(account_id: str, repo: dict[str, Any], head: str) -> str:
    repo_id = str(
        repo.get("remote_hash")
        or hashlib.sha256(str(repo.get("root") or "").encode("utf-8")).hexdigest()[:16]
    )
    rev = (
        head
        if _BUNDLE_REV_RE.match(head)
        else hashlib.sha256(head.encode("utf-8")).hexdigest()[:16]
    )
    return f"workspace-snapshots/{account_id}/bundles/{repo_id}/{rev}.bundle"


def _warn_local_commits_unrestorable(repo: dict[str, Any], warnings: list[str]) -> None:
    base = _repo_base(repo)
    head = _repo_head(repo)
    if not (base and head and head != base):
        return
    ahead = repo.get("ahead")
    suffix = str(ahead) if isinstance(ahead, int) else "unknown"
    _append_warning(
        warnings,
        f"local_commits_not_restorable:{repo.get('root')}:ahead={suffix}",
    )


async def _prepare_repo_bundles(
    provider: Any,
    sandbox_name: str,
    repos: list[dict[str, Any]],
    *,
    account_id: str,
    store: ArtifactStore | None,
    settings: Settings,
    warnings: list[str],
) -> None:
    """为本地提交/无 base 的仓库生成 bundle 并存对象存储(超限/失败降级告警)。"""
    for repo in repos:
        if not _needs_repo_bundle(repo):
            continue
        if not settings.snapshot_bundle_enabled or store is None:
            _warn_local_commits_unrestorable(repo, warnings)
            continue
        root = str(repo.get("root") or "")
        head = _repo_head(repo)
        base = _repo_base(repo)
        tmp_path = f"/tmp/ws-bundle-{uuid4().hex}.bundle"
        rev_args = ["HEAD"]
        if base and head != base:
            rev_args.append(f"^{base}")
        data: bytes | None = None
        try:
            result = await provider.exec(
                sandbox_name,
                ["git", "-C", root, "bundle", "create", tmp_path, *rev_args],
                timeout_seconds=settings.snapshot_git_timeout_seconds,
            )
            if result.exit_code == 0:
                data = await provider.read_file(sandbox_name, tmp_path)
            else:
                logger.warning(
                    "workspace bundle create failed",
                    repo=root,
                    exit_code=result.exit_code,
                    stderr=result.stderr[:300],
                )
        except Exception as exc:  # noqa: BLE001 - bundle 失败降级告警
            logger.warning(
                "workspace bundle create failed",
                repo=root,
                error=f"{type(exc).__name__}: {exc}",
            )
        finally:
            with suppress(Exception):
                await provider.exec(
                    sandbox_name,
                    ["rm", "-f", "--", tmp_path],
                    timeout_seconds=settings.snapshot_git_timeout_seconds,
                )
        if not data:
            _append_warning(warnings, f"git_bundle_failed:{root}")
            _warn_local_commits_unrestorable(repo, warnings)
            continue
        if len(data) > settings.snapshot_bundle_max_bytes:
            _append_warning(warnings, f"git_bundle_too_large:{root}")
            _warn_local_commits_unrestorable(repo, warnings)
            continue
        key = _bundle_object_key(account_id, repo, head)
        try:
            await store.put(key, data, content_type="application/x-git-bundle")
        except Exception as exc:  # noqa: BLE001 - 存储失败降级告警
            logger.warning(
                "workspace bundle store failed",
                repo=root,
                object_key=key,
                error=f"{type(exc).__name__}: {exc}",
            )
            _append_warning(warnings, f"git_bundle_store_failed:{root}")
            _warn_local_commits_unrestorable(repo, warnings)
            continue
        repo["bundle_key"] = key
        repo["bundle_base"] = base if base and head != base else None
        repo["bundle_sha256"] = hashlib.sha256(data).hexdigest()
        repo["bundle_size"] = len(data)


async def checkpoint_workspace_snapshot(
    session: AsyncSession,
    account_id: str,
    scope_key: str,
    *,
    provider: Any,
    store: ArtifactStore | None,
    settings: Settings,
    run_id: str | None = None,
    workspace_id: str | None = None,
) -> WorkspaceSnapshot:
    """把当前 scope 对应沙箱的 /workspace 打包成最新快照。"""
    statement = SandboxRepository(session).scoped(
        account_id,
        SandboxInstance.scope_key == scope_key,
    )
    sandbox = await session.scalar(statement)
    if sandbox is None:
        raise NotFoundError(
            "sandbox.not_found",
            "该会话没有可用沙箱",
            details={"scope_key": scope_key},
        )
    await _ensure_usable(session, sandbox, provider)
    sandbox_name = sandbox.external_name
    ignore = _ignore_dirs(settings)
    max_depth = min(settings.sandbox_manifest_max_depth, 8)
    entries = await provider.list_dir(
        sandbox_name, WORKSPACE_ROOT, depth=max_depth, ignore_dirs=ignore
    )
    files = [entry for entry in entries if entry.kind == "file"]
    repos_roots = await _detect_repos(provider, sandbox_name)
    repos: list[dict[str, Any]] = []
    warnings: list[str] = []
    for root in repos_roots:
        repos.append(await _repo_meta(provider, sandbox_name, root))
    mode = "git_overlay" if repos else "archive"

    items: list[tuple[str, bytes]] = []
    manifest: list[dict[str, Any]] = []
    used_bytes = 0
    truncated = False
    max_entries = settings.snapshot_max_entries
    max_file = settings.snapshot_max_file_bytes
    max_total = settings.snapshot_max_bytes
    seen: set[str] = set()

    async def _include(
        arcname: str, source_path: str, size: int, modified: float | None
    ) -> bool:
        nonlocal used_bytes, truncated
        if len(items) >= max_entries:
            truncated = True
            return False
        if size > max_file:
            warnings.append(f"file_too_large:{source_path}")
            return False
        if used_bytes + size > max_total:
            truncated = True
            return False
        data = await _read_file(provider, sandbox_name, source_path)
        if data is None:
            return False
        if len(data) > max_file:
            warnings.append(f"file_too_large:{source_path}")
            return False
        if used_bytes + len(data) > max_total:
            truncated = True
            return False
        used_bytes += len(data)
        items.append((arcname, data))
        manifest.append(
            {
                "path": source_path,
                "size_bytes": len(data),
                "modified": modified,
                "kind": "file",
                "mode": mode,
            }
        )
        return True

    # Git 仓库:只收脏/未跟踪文件
    repo_file_paths: set[str] = set()
    for idx, repo in enumerate(repos):
        root = str(repo["root"])
        for rel in list(repo.get("changed") or []):
            source = posixpath.join(root, rel)
            if source in repo_file_paths:
                continue
            repo_file_paths.add(source)
            arcname = f"repos/{idx}/{rel}"
            data = await _read_file(provider, sandbox_name, source)
            if data is None:
                repo.setdefault("deleted", []).append(rel)
                continue
            if len(data) > max_file:
                warnings.append(f"file_too_large:{source}")
                continue
            if used_bytes + len(data) > max_total:
                truncated = True
                continue
            used_bytes += len(data)
            items.append((arcname, data))
            manifest.append(
                {
                    "path": source,
                    "size_bytes": len(data),
                    "modified": None,
                    "kind": "file",
                    "mode": mode,
                }
            )

    # 仓库外文件:archive 模式收全部,git 模式只收松散文件
    for entry in files:
        if entry.path in repo_file_paths:
            continue
        if any(_under(entry.path, root) for root in repos_roots):
            continue
        rel = _safe_rel(entry.path[len(WORKSPACE_ROOT) :])
        if rel is None or entry.path in seen:
            continue
        seen.add(entry.path)
        arcname = rel if not repos else f"loose/{rel}"
        await _include(arcname, entry.path, entry.size, entry.modified)

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for arcname, data in items:
            _tar_add(tar, arcname, data)
    payload = buffer.getvalue()
    digest = hashlib.sha256(payload).hexdigest()
    await _prepare_repo_bundles(
        provider,
        sandbox_name,
        repos,
        account_id=account_id,
        store=store,
        settings=settings,
        warnings=warnings,
    )
    repo = WorkspaceSnapshotRepository(session)
    existing = await repo.find_by_scope(account_id, scope_key)
    old_keys = _snapshot_object_keys(existing) if existing is not None else set()
    version = (existing.version + 1) if existing is not None else 1
    storage = DATABASE_BACKEND if store is None else store.backend
    object_key: str | None = None
    content_bytes: bytes | None = payload if store is None else None
    if store is not None:
        scope_hash = hashlib.sha256(scope_key.encode("utf-8")).hexdigest()[:16]
        object_key = f"workspace-snapshots/{account_id}/{scope_hash}/v{version}.tar.gz"
        await store.put(object_key, payload, content_type="application/gzip")
    record = existing or WorkspaceSnapshot(
        id=uuid4().hex,
        account_id=account_id,
        scope_key=scope_key,
        version=version,
    )
    record.workspace_id = workspace_id or sandbox.workspace_id
    record.run_id = run_id or sandbox.run_id
    record.version = version
    record.mode = mode
    record.storage = storage
    record.object_key = object_key
    record.content_bytes = content_bytes
    record.size_bytes = len(payload)
    record.sha256 = digest
    record.entry_count = len(items)
    record.truncated = truncated
    record.manifest = manifest
    record.repos = repos
    record.warnings = warnings
    record.expires_at = (
        datetime.now(UTC) + timedelta(days=settings.snapshot_retention_days)
        if settings.snapshot_retention_days > 0
        else None
    )
    if existing is None:
        await repo.add(record)
    else:
        await session.flush()
    new_keys = {object_key} if object_key else set()
    for item in repos:
        if isinstance(item, dict) and item.get("bundle_key"):
            new_keys.add(str(item["bundle_key"]))
    for key in sorted(old_keys - new_keys):
        # 共享 bundle 可能仍被同账号其它快照引用,不能随本快照替换直接删
        if await repo.is_object_key_referenced(
            account_id, key, exclude_ids=(record.id,)
        ):
            continue
        await _delete_object_quietly(
            store,
            key,
            snapshot_id=record.id,
            reason="replaced",
        )
    return record


async def _load_payload(
    snapshot: WorkspaceSnapshot, store: ArtifactStore | None
) -> bytes | None:
    if snapshot.content_bytes is not None:
        return bytes(snapshot.content_bytes)
    if snapshot.object_key and store is not None:
        return await store.get(snapshot.object_key)
    return None


async def _provider_exec_ok(
    provider: Any,
    sandbox_name: str,
    argv: list[str],
    *,
    timeout_seconds: int | None = None,
) -> bool:
    try:
        result = await provider.exec(
            sandbox_name, argv, timeout_seconds=timeout_seconds
        )
    except Exception as exc:  # noqa: BLE001 - git 恢复失败只告警
        logger.warning(
            "workspace snapshot git command failed",
            sandbox=sandbox_name,
            argv=argv[:4],
            error=f"{type(exc).__name__}: {exc}",
        )
        return False
    return result.exit_code == 0


async def _ensure_git_parent(
    provider: Any,
    sandbox_name: str,
    root: str,
    settings: Settings,
) -> None:
    parent = posixpath.dirname(root)
    if parent and parent not in ("/", WORKSPACE_ROOT):
        await _provider_exec_ok(
            provider,
            sandbox_name,
            ["mkdir", "-p", parent],
            timeout_seconds=settings.snapshot_git_timeout_seconds,
        )


async def _write_bundle_temp(
    provider: Any, sandbox_name: str, data: bytes
) -> str | None:
    path = f"/tmp/ws-restore-{uuid4().hex}.bundle"
    try:
        await provider.write_file(sandbox_name, path, data)
    except Exception as exc:  # noqa: BLE001 - 写临时 bundle 失败只告警
        logger.warning(
            "workspace restore bundle write failed",
            sandbox=sandbox_name,
            error=f"{type(exc).__name__}: {exc}",
        )
        return None
    return path


async def _remove_temp(provider: Any, sandbox_name: str, path: str) -> None:
    with suppress(Exception):
        await provider.exec(sandbox_name, ["rm", "-f", "--", path])


async def _git_clone_bundle(
    provider: Any,
    sandbox_name: str,
    root: str,
    bundle_path: str,
    commit: str,
    settings: Settings,
) -> bool:
    await _ensure_git_parent(provider, sandbox_name, root, settings)
    cloned = await _provider_exec_ok(
        provider,
        sandbox_name,
        ["git", "clone", "--no-checkout", bundle_path, root],
        timeout_seconds=settings.snapshot_git_timeout_seconds,
    )
    if not cloned:
        return False
    return await _provider_exec_ok(
        provider,
        sandbox_name,
        ["git", "-C", root, "checkout", commit],
        timeout_seconds=settings.snapshot_git_timeout_seconds,
    )


async def _git_clone_remote(
    provider: Any,
    sandbox_name: str,
    root: str,
    remote: str,
    settings: Settings,
) -> bool:
    await _ensure_git_parent(provider, sandbox_name, root, settings)
    return await _provider_exec_ok(
        provider,
        sandbox_name,
        [
            "git",
            "clone",
            "--no-checkout",
            "--filter=blob:none",
            remote,
            root,
        ],
        timeout_seconds=settings.snapshot_git_timeout_seconds,
    )


async def _git_checkout(
    provider: Any,
    sandbox_name: str,
    root: str,
    commit: str,
    settings: Settings,
) -> bool:
    return await _provider_exec_ok(
        provider,
        sandbox_name,
        ["git", "-C", root, "checkout", commit],
        timeout_seconds=settings.snapshot_git_timeout_seconds,
    )


async def _git_fetch_bundle(
    provider: Any,
    sandbox_name: str,
    root: str,
    bundle_path: str,
    commit: str,
    settings: Settings,
) -> bool:
    fetched = await _provider_exec_ok(
        provider,
        sandbox_name,
        ["git", "-C", root, "fetch", bundle_path, "HEAD"],
        timeout_seconds=settings.snapshot_git_timeout_seconds,
    )
    if not fetched:
        return False
    return await _git_checkout(provider, sandbox_name, root, commit, settings)


async def _load_repo_bundle(
    store: ArtifactStore | None,
    repo_item: dict[str, Any],
    settings: Settings,
    warnings: list[str],
) -> bytes | None:
    key = repo_item.get("bundle_key")
    if not key or store is None:
        return None
    root = str(repo_item.get("root") or "")
    try:
        data = await store.get(str(key))
    except Exception as exc:  # noqa: BLE001
        _append_warning(
            warnings, f"repo_bundle_load_failed:{root}:{type(exc).__name__}"
        )
        return None
    if data is None:
        _append_warning(warnings, f"repo_bundle_missing:{root}")
        return None
    if len(data) > settings.snapshot_bundle_max_bytes:
        _append_warning(warnings, f"git_bundle_too_large:{root}")
        return None
    expected = str(repo_item.get("bundle_sha256") or "")
    if expected and hashlib.sha256(data).hexdigest() != expected:
        _append_warning(warnings, f"repo_bundle_checksum_mismatch:{root}")
        return None
    return data


async def _restore_repo_from_mirror(
    account_id: str,
    repo_item: dict[str, Any],
    target: str,
    provider: Any,
    sandbox_name: str,
    root: str,
    settings: Settings,
    warnings: list[str],
) -> bool:
    remote = str(repo_item.get("remote") or "").strip()
    if not settings.snapshot_mirror_enabled or not remote or not target:
        return False
    branch = repo_item.get("branch")
    mirror = await ensure_mirror_repo(
        account_id,
        remote,
        commit=target,
        branch=str(branch) if branch else None,
        settings=settings,
    )
    if mirror is None:
        return False
    data = await export_bundle_from_mirror(mirror, target, settings=settings)
    if not data:
        return False
    if len(data) > settings.snapshot_bundle_max_bytes:
        _append_warning(warnings, f"git_bundle_too_large:{root}")
        return False
    bundle_path = await _write_bundle_temp(provider, sandbox_name, data)
    if bundle_path is None:
        _append_warning(warnings, f"repo_bundle_write_failed:{root}")
        return False
    try:
        return await _git_clone_bundle(
            provider, sandbox_name, root, bundle_path, target, settings
        )
    finally:
        await _remove_temp(provider, sandbox_name, bundle_path)


async def _restore_git_repo(
    account_id: str,
    repo_item: dict[str, Any],
    provider: Any,
    sandbox_name: str,
    store: ArtifactStore | None,
    settings: Settings,
    warnings: list[str],
) -> None:
    root = str(repo_item.get("root") or "")
    head = _repo_head(repo_item)
    if not head:
        _append_warning(warnings, f"repo_base_unavailable:{root}")
        return
    base = _repo_base(repo_item)
    remote = str(repo_item.get("remote") or "").strip()
    local_commits = bool(base and head != base)
    target = base if local_commits else head
    checked_out: str | None = None

    # 1) 宿主机 bare mirror(最快、可零网络;缓存未命中时由 mirror 模块尝试 fetch)
    if await _restore_repo_from_mirror(
        account_id,
        repo_item,
        target,
        provider,
        sandbox_name,
        root,
        settings,
        warnings,
    ):
        checked_out = target

    # 2) 对象存储完整 bundle(无 base 的仓库可零网络直接重建)
    bundle_key = repo_item.get("bundle_key")
    bundle_base = repo_item.get("bundle_base")
    incremental = bool(bundle_key and bundle_base)
    if checked_out is None and bundle_key and not incremental:
        data = await _load_repo_bundle(store, repo_item, settings, warnings)
        if data is not None:
            bundle_path = await _write_bundle_temp(provider, sandbox_name, data)
            if bundle_path is None:
                _append_warning(warnings, f"repo_bundle_write_failed:{root}")
            else:
                try:
                    if await _git_clone_bundle(
                        provider, sandbox_name, root, bundle_path, head, settings
                    ):
                        checked_out = head
                finally:
                    await _remove_temp(provider, sandbox_name, bundle_path)

    # 3) 远端 clone 兜底(需要沙箱网络与可用的 remote)
    if checked_out is None and remote:
        if await _git_clone_remote(provider, sandbox_name, root, remote, settings):
            if await _git_checkout(provider, sandbox_name, root, target, settings):
                checked_out = target
            else:
                _append_warning(warnings, f"repo_checkout_failed:{root}")
        else:
            _append_warning(warnings, f"repo_restore_failed:{root}")

    # 4) 本地提交:在 base 之上应用增量 bundle;不可用时保留 base 并告警
    if local_commits:
        if checked_out == base:
            applied = False
            if incremental:
                data = await _load_repo_bundle(store, repo_item, settings, warnings)
                if data is not None:
                    bundle_path = await _write_bundle_temp(provider, sandbox_name, data)
                    if bundle_path is None:
                        _append_warning(warnings, f"repo_bundle_write_failed:{root}")
                    else:
                        try:
                            applied = await _git_fetch_bundle(
                                provider,
                                sandbox_name,
                                root,
                                bundle_path,
                                head,
                                settings,
                            )
                        finally:
                            await _remove_temp(provider, sandbox_name, bundle_path)
            if applied:
                checked_out = head
            else:
                _warn_local_commits_unrestorable(repo_item, warnings)
                if not incremental:
                    # 旧路径:远端可能已包含该提交,直接按 head checkout 试一次
                    if await _git_checkout(
                        provider, sandbox_name, root, head, settings
                    ):
                        checked_out = head
                    else:
                        _append_warning(warnings, f"repo_checkout_failed:{root}")
        elif checked_out is None:
            _warn_local_commits_unrestorable(repo_item, warnings)
    if checked_out is None and not remote and not bundle_key:
        _append_warning(warnings, f"repo_base_unavailable:{root}")


async def restore_workspace_snapshot(
    session: AsyncSession,
    account_id: str,
    scope_key: str,
    sandbox: SandboxInstance,
    *,
    provider: Any,
    store: ArtifactStore | None,
    settings: Settings,
) -> list[str]:
    """把最新快照恢复到刚创建/重建的沙箱;返回告警列表(失败不抛出)。"""
    if not settings.sandbox_snapshot_enabled:
        return []
    repo = WorkspaceSnapshotRepository(session)
    snapshot = await repo.find_by_scope(account_id, scope_key)
    if snapshot is None:
        return []
    warnings = list(snapshot.warnings or [])
    try:
        payload = await _load_payload(snapshot, store)
    except Exception as exc:  # noqa: BLE001 - 读取失败只告警
        logger.warning(
            "workspace snapshot load failed",
            scope_key=scope_key,
            error=f"{type(exc).__name__}: {exc}",
        )
        return [*warnings, f"snapshot_load_failed:{type(exc).__name__}"]
    if payload is None:
        return [*warnings, "snapshot_object_missing"]
    try:
        tar = tarfile.open(  # noqa: SIM115 - 在函数内统一 with 管理
            fileobj=io.BytesIO(payload), mode="r:gz"
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "workspace snapshot archive broken",
            scope_key=scope_key,
            error=f"{type(exc).__name__}: {exc}",
        )
        return [*warnings, "snapshot_archive_invalid"]
    sandbox_name = sandbox.external_name
    repo_roots = [
        str(item.get("root"))
        for item in (snapshot.repos or [])
        if isinstance(item, dict) and item.get("root")
    ]
    with tar:
        members = {
            member.name: member for member in tar.getmembers() if member.isfile()
        }
        if snapshot.mode == "git_overlay":
            for item in snapshot.repos or []:
                if not isinstance(item, dict):
                    continue
                root = str(item.get("root") or "")
                if not (
                    root == WORKSPACE_ROOT or root.startswith(WORKSPACE_ROOT + "/")
                ):
                    warnings.append(f"repo_root_invalid:{root}")
                    continue
                try:
                    await _restore_git_repo(
                        account_id,
                        item,
                        provider,
                        sandbox_name,
                        store,
                        settings,
                        warnings,
                    )
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"repo_restore_error:{root}:{type(exc).__name__}")
                for rel in item.get("deleted") or []:
                    safe = _safe_rel(str(rel))
                    if safe is None:
                        continue
                    with suppress(Exception):
                        await provider.exec(
                            sandbox_name,
                            ["rm", "-f", "--", posixpath.join(root, safe)],
                        )
        created_parents: set[str] = set()
        for name, member in members.items():
            target: str | None = None
            if snapshot.mode == "git_overlay":
                if name.startswith("repos/"):
                    parts = name.split("/", 2)
                    if (
                        len(parts) == 3
                        and parts[1].isdigit()
                        and int(parts[1]) < len(repo_roots)
                    ):
                        rel = _safe_rel(parts[2])
                        if rel:
                            target = posixpath.join(repo_roots[int(parts[1])], rel)
                elif name.startswith("loose/"):
                    rel = _safe_rel(name[len("loose/") :])
                    if rel:
                        target = posixpath.join(WORKSPACE_ROOT, rel)
            else:
                rel = _safe_rel(name)
                if rel:
                    target = posixpath.join(WORKSPACE_ROOT, rel)
            if target is None:
                continue
            extracted = tar.extractfile(member)
            if extracted is None:
                continue
            data = extracted.read()
            try:
                parent = posixpath.dirname(target)
                if (
                    parent
                    and parent != WORKSPACE_ROOT
                    and parent not in created_parents
                ):
                    await provider.exec(sandbox_name, ["mkdir", "-p", parent])
                    created_parents.add(parent)
                await provider.write_file(sandbox_name, target, data)
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"restore_write_failed:{target}:{type(exc).__name__}")
    if snapshot.truncated:
        warnings.append("snapshot_truncated")
    if warnings:
        logger.warning(
            "workspace snapshot restored with warnings",
            scope_key=scope_key,
            warning_count=len(warnings),
        )
    return warnings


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
