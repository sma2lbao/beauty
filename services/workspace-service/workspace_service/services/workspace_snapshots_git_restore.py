"""git_overlay 快照恢复:mirror / 对象存储 bundle / 远端 clone 三优先级。"""

from __future__ import annotations

import hashlib
import posixpath
from contextlib import suppress
from typing import Any
from uuid import uuid4

import structlog
from common.artifacts import ArtifactStore

from workspace_service.core.config import Settings
from workspace_service.services.workspace_snapshot_git import WORKSPACE_ROOT
from workspace_service.services.workspace_snapshot_mirror import (
    ensure_mirror_repo,
    export_bundle_from_mirror,
)
from workspace_service.services.workspace_snapshots_common import (
    _append_warning,
    _repo_base,
    _repo_head,
    _warn_local_commits_unrestorable,
)

logger = structlog.get_logger(__name__)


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
