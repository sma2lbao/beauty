"""会话工作区快照共享工具:对象清理引用保护、bundle 生成与告警。"""

from __future__ import annotations

import hashlib
import io
import re
import tarfile
from contextlib import suppress
from typing import Any
from uuid import uuid4

import structlog
from common.artifacts import ArtifactStore
from common.errors import AppError, NotFoundError
from sqlalchemy.ext.asyncio import AsyncSession

from workspace_service.core.config import Settings
from workspace_service.models.snapshot import WorkspaceSnapshot
from workspace_service.repositories import WorkspaceSnapshotRepository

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
