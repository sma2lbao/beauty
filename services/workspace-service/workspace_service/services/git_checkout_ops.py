"""Git checkout 的底层操作:沙箱内 git 命令、短时凭据 helper 与远端拉取。"""

from __future__ import annotations

import posixpath
from contextlib import suppress
from typing import Any
from urllib.parse import urlsplit

from common.errors import AppError, UpstreamError

from workspace_service.core.config import Settings
from workspace_service.services.git_lease import GitLease
from workspace_service.services.workspace_snapshot_mirror import is_remote_allowed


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
