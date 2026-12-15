"""会话工作区快照的 Git 探测与元数据采集(git_overlay 模式)。"""

from __future__ import annotations

import hashlib
from typing import Any
from urllib.parse import urlsplit, urlunsplit

WORKSPACE_ROOT = "/workspace"
MAX_GIT_DEPTH = 3


def _safe_rel(path: str) -> str | None:
    raw = str(path or "").replace("\\", "/").lstrip("/")
    if not raw or "\x00" in raw:
        return None
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        return None
    return "/".join(parts)


def _sanitize_remote(url: str) -> str | None:
    text = url.strip()
    if not text:
        return None
    if "://" in text:
        parts = urlsplit(text)
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        return urlunsplit((parts.scheme, host, parts.path, parts.query, ""))
    # scp 风格(user@host:path)本身不含令牌,原样保留
    return text


def remote_hash(remote: str | None) -> str | None:
    """已去凭据 remote 的稳定短哈希(用于镜像/bundle 路径与复用)。"""
    text = str(remote or "").strip()
    if not text:
        return None
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


async def _git(
    provider: Any, sandbox_name: str, root: str, args: list[str]
) -> str | None:
    try:
        result = await provider.exec(sandbox_name, ["git", "-C", root, *args])
    except Exception:  # noqa: BLE001 - git 不可用/运行时错误降级
        return None
    if result.exit_code != 0:
        return None
    return result.stdout


def _nul_paths(text: str | None) -> list[str]:
    if not text:
        return []
    paths: list[str] = []
    for raw in text.split("\0"):
        rel = _safe_rel(raw)
        if rel and rel not in paths:
            paths.append(rel)
    return paths


async def _detect_repos(provider: Any, sandbox_name: str) -> list[str]:
    try:
        result = await provider.exec(
            sandbox_name,
            [
                "find",
                WORKSPACE_ROOT,
                "-maxdepth",
                str(MAX_GIT_DEPTH),
                "-name",
                ".git",
                "-type",
                "d",
                "-prune",
                "-print",
            ],
        )
    except Exception:  # noqa: BLE001
        return []
    if result.exit_code != 0:
        return []
    roots: list[str] = []
    for line in result.stdout.splitlines():
        path = line.strip()
        if not path.endswith("/.git"):
            continue
        root = path[: -len("/.git")] or "/"
        if (root == WORKSPACE_ROOT or root.startswith(WORKSPACE_ROOT + "/")) and (
            root not in roots
        ):
            roots.append(root)
    return sorted(roots)


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


async def _repo_meta(provider: Any, sandbox_name: str, root: str) -> dict[str, Any]:
    head = (
        await _git(provider, sandbox_name, root, ["rev-parse", "HEAD"]) or ""
    ).strip()
    branch = (
        await _git(provider, sandbox_name, root, ["rev-parse", "--abbrev-ref", "HEAD"])
        or ""
    ).strip()
    remote = (
        await _git(
            provider, sandbox_name, root, ["config", "--get", "remote.origin.url"]
        )
        or ""
    ).strip()
    diff = _nul_paths(
        await _git(provider, sandbox_name, root, ["diff", "--name-only", "-z"])
    )
    staged = _nul_paths(
        await _git(
            provider, sandbox_name, root, ["diff", "--cached", "--name-only", "-z"]
        )
    )
    untracked = _nul_paths(
        await _git(
            provider,
            sandbox_name,
            root,
            ["ls-files", "--others", "--exclude-standard", "-z"],
        )
    )
    changed: list[str] = []
    for rel in [*diff, *staged, *untracked]:
        if rel not in changed:
            changed.append(rel)
    base_commit: str | None = None
    ahead: int | None = None
    sanitized = _sanitize_remote(remote)
    if head and sanitized and branch and branch != "HEAD":
        base_text = (
            await _git(
                provider,
                sandbox_name,
                root,
                ["rev-parse", "--verify", f"origin/{branch}"],
            )
            or ""
        ).strip()
        if base_text:
            base_commit = base_text
            ahead_text = await _git(
                provider,
                sandbox_name,
                root,
                ["rev-list", "--count", f"origin/{branch}..HEAD"],
            )
            if ahead_text and ahead_text.strip().isdigit():
                ahead = int(ahead_text.strip())
    return {
        "root": root,
        "remote": sanitized,
        "remote_hash": remote_hash(sanitized),
        "commit": head or None,
        "head_commit": head or None,
        "base_commit": base_commit,
        "ahead": ahead,
        "branch": branch or None,
        "changed": changed,
        "deleted": [],
    }
