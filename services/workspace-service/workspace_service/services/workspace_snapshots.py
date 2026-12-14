"""会话工作区快照:checkpoint 打包/入库与 ensure 恢复。

- archive:非 Git 工作区整目录 tar.gz(跳过依赖/构建目录);
- git_overlay:检测到 Git 仓库时只存仓库元数据(remote/commit/branch)+
  脏文件/未跟踪文件与仓库外文件,clean 的已跟踪文件通过远端 checkout 重建;
- 快照按 (account_id, scope_key) 唯一,内容走 ArtifactStore(database 后端存
  content_bytes);沙箱重建时 restore 失败只告警、不阻塞沙箱创建。
"""

from __future__ import annotations

import hashlib
import io
import posixpath
import tarfile
from contextlib import suppress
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

logger = structlog.get_logger(__name__)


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


async def _read_file(provider: Any, sandbox_name: str, path: str) -> bytes | None:
    try:
        return await provider.read_file(sandbox_name, path)
    except NotFoundError:
        return None
    except AppError as exc:
        if exc.code == "sandbox.file_not_found":
            return None
        raise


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
        repos.append(await _repo_meta(provider, sandbox_name, root, warnings))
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
    repo = WorkspaceSnapshotRepository(session)
    existing = await repo.find_by_scope(account_id, scope_key)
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
    if existing is None:
        await repo.add(record)
    else:
        await session.flush()
    return record


async def _load_payload(
    snapshot: WorkspaceSnapshot, store: ArtifactStore | None
) -> bytes | None:
    if snapshot.content_bytes is not None:
        return bytes(snapshot.content_bytes)
    if snapshot.object_key and store is not None:
        return await store.get(snapshot.object_key)
    return None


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
                remote = item.get("remote")
                commit = item.get("commit")
                if remote and commit:
                    try:
                        parent = posixpath.dirname(root)
                        if parent and parent not in ("/", WORKSPACE_ROOT):
                            await provider.exec(sandbox_name, ["mkdir", "-p", parent])
                        clone = await provider.exec(
                            sandbox_name,
                            [
                                "git",
                                "clone",
                                "--no-checkout",
                                "--filter=blob:none",
                                str(remote),
                                root,
                            ],
                        )
                        if clone.exit_code != 0:
                            warnings.append(f"repo_restore_failed:{root}")
                        else:
                            checkout = await provider.exec(
                                sandbox_name,
                                ["git", "-C", root, "checkout", str(commit)],
                            )
                            if checkout.exit_code != 0:
                                warnings.append(f"repo_checkout_failed:{root}")
                    except Exception as exc:  # noqa: BLE001
                        warnings.append(
                            f"repo_restore_error:{root}:{type(exc).__name__}"
                        )
                else:
                    warnings.append(f"repo_base_unavailable:{root}")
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
