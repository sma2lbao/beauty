"""工作区清单查询:跳过依赖/构建目录,供快照基线与交付物 diff 使用。"""

from __future__ import annotations

from common.errors import AppError, UpstreamError
from sqlalchemy.ext.asyncio import AsyncSession

from workspace_service.core.config import Settings
from workspace_service.repositories import SandboxRepository
from workspace_service.schemas.sandbox import (
    MAX_MANIFEST_DEPTH,
    MAX_MANIFEST_ENTRIES,
    ensure_workspace_path,
)
from workspace_service.services.sandbox_lifecycle import (
    _ensure_usable,
    _handle_runtime_stopped,
)
from workspace_service.services.sandbox_provider import FileEntry, SandboxProvider


async def manifest_sandbox(
    session: AsyncSession,
    account_id: str,
    sandbox_id: str,
    path: str,
    depth: int,
    max_entries: int,
    provider: SandboxProvider,
    settings: Settings,
) -> tuple[list[FileEntry], bool]:
    """工作区清单:跳过配置里的依赖/构建目录,按路径排序并截断。

    与 list_tree 分开的限额(默认更深/更多),供 orchestrator 做快照基线与
    交付物 diff;服务端再夹一次深度、条目数与忽略目录,防调用方绕过。
    """
    record = await SandboxRepository(session).require_for_account(
        account_id, sandbox_id
    )
    await _ensure_usable(session, record, provider)
    safe_path = ensure_workspace_path(path)
    bounded_depth = max(
        1,
        min(depth, MAX_MANIFEST_DEPTH, settings.sandbox_manifest_max_depth),
    )
    bounded_entries = max(
        1,
        min(max_entries, MAX_MANIFEST_ENTRIES, settings.sandbox_manifest_max_entries),
    )
    ignore_dirs = frozenset(
        item.strip()
        for item in settings.sandbox_manifest_ignore_dirs.split(",")
        if item.strip()
    )
    try:
        entries = await provider.list_dir(
            record.external_name,
            safe_path,
            depth=bounded_depth,
            ignore_dirs=ignore_dirs,
        )
    except AppError as exc:
        await _handle_runtime_stopped(session, record, exc)
        raise
    except Exception as exc:
        raise UpstreamError(
            "sandbox.provider_error",
            "列举沙箱工作区清单失败",
            details={"sandbox_id": record.id, "path": safe_path},
        ) from exc
    base = safe_path.rstrip("/")
    filtered = [
        entry
        for entry in entries
        if not ignore_dirs
        or not any(
            part in ignore_dirs
            for part in (
                entry.path[len(base) :].lstrip("/") if base else entry.path.lstrip("/")
            ).split("/")
        )
    ]
    filtered.sort(key=lambda entry: entry.path)
    if len(filtered) > bounded_entries:
        return filtered[:bounded_entries], True
    return filtered, False
