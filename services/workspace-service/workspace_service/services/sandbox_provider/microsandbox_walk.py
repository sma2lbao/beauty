"""microsandbox 工作区递归遍历:与 provider 解耦的纯遍历实现。"""

from __future__ import annotations

from typing import Any

from .protocols import FileEntry
from .utils import (
    _fs_entry_kind,
    _fs_entry_modified,
    _fs_entry_path,
    _fs_entry_size,
)


async def walk_entries(
    sandbox: Any,
    path: str,
    depth: int,
    out: list[FileEntry] | None = None,
    *,
    ignore_dirs: frozenset[str] = frozenset(),
) -> list[FileEntry]:
    """DFS 递归收集条目:同级按名字排序,目录项先于其子项。"""
    collected = [] if out is None else out
    entries = await sandbox.fs.list(path)
    derived = [(entry, _fs_entry_path(entry, path)) for entry in entries]
    for entry, child in sorted(derived, key=lambda pair: pair[1]):
        if not child or child == path:  # 无名/自指条目:跳过,避免自己套自己
            continue
        kind = _fs_entry_kind(entry)
        if kind == "dir" and child.rsplit("/", 1)[-1] in ignore_dirs:
            continue
        collected.append(
            FileEntry(
                path=child,
                kind=kind,
                size=0 if kind == "dir" else _fs_entry_size(entry),
                modified=_fs_entry_modified(entry),
            )
        )
        if kind == "dir" and depth > 1:
            await walk_entries(
                sandbox,
                child,
                depth - 1,
                collected,
                ignore_dirs=ignore_dirs,
            )
    return collected
