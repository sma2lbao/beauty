"""宿主机 Git bare mirror 缓存:按 (account_id, remote_hash) 隔离。

供 ``git_overlay`` 快照恢复的第一优先级来源使用:

- 镜像目录位于 ``snapshot_mirror_root/<account_hash>/<remote_hash>.git``;
- 本地已有目标 commit 时直接导出 bundle(零网络、不受沙箱网络策略限制);
- 没有目标 commit 时先做远端地址校验/解析拦截校验,再在宿主机 fetch;
- remote 来自沙箱内仓库配置,视为不可信输入:只允许无凭据的 http(s) URL,
  拒绝 file://、带用户名/密码的 URL 与私网/回环/元数据地址;
- 凭据永不写入镜像、快照或日志。
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import tempfile
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import structlog

from workspace_service.core.config import Settings
from workspace_service.services.egress import is_blocked_host, resolve_blocked_addresses

logger = structlog.get_logger(__name__)

REMOTE_HASH_RE = re.compile(r"^[0-9a-f]{16}$")
REV_RE = re.compile(r"^[0-9a-fA-F]{4,64}$")

#: 同镜像目录的 fetch 单飞锁(进程内);避免并发恢复同时 fetch 同一仓库。
_MIRROR_LOCKS: dict[str, asyncio.Lock] = {}


def remote_hash(remote: str | None) -> str | None:
    """对已去凭据的 remote 生成稳定短哈希;空值返回 None。"""
    text = str(remote or "").strip()
    if not text:
        return None
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def mirror_root(settings: Settings) -> Path:
    raw = settings.snapshot_mirror_root.strip()
    base = (
        Path(raw).expanduser() if raw else Path.cwd() / ".cache" / "workspace-mirrors"
    )
    return base.resolve()


def mirror_repo_path(
    settings: Settings, account_id: str, remote_hash_value: str
) -> Path:
    """镜像目录路径;remote_hash 非 16 位 hex 时拒绝(防路径注入)。"""
    if not REMOTE_HASH_RE.match(remote_hash_value):
        raise ValueError("invalid remote_hash")
    account_key = hashlib.sha256(account_id.encode("utf-8")).hexdigest()[:16]
    return mirror_root(settings) / account_key / f"{remote_hash_value}.git"


def is_remote_allowed(remote: str | None) -> bool:
    """宿主机 fetch 使用的 remote 白名单:仅允许无凭据 http(s) 公网地址。"""
    text = str(remote or "").strip()
    if not text or "://" not in text:
        return False
    parts = urlsplit(text)
    if parts.scheme.lower() not in ("http", "https"):
        return False
    if parts.username is not None or parts.password is not None:
        return False
    host = parts.hostname or ""
    return bool(host) and not is_blocked_host(host)


async def _run_git(
    args: list[str],
    *,
    timeout_seconds: float,
    username: str | None = None,
    password: str | None = None,
) -> tuple[int, str, str]:
    env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "true",
    }
    with ExitStack() as stack:
        if username and password:
            tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            script = tmp / "askpass.sh"
            script.write_text(
                "#!/bin/sh\n"
                'case "$1" in\n'
                '  *sername*) printf "%s\\n" "$GIT_USERNAME" ;;\n'
                '  *) printf "%s\\n" "$GIT_PASSWORD" ;;\n'
                "esac\n"
            )
            script.chmod(0o700)
            env.update(
                {
                    "GIT_ASKPASS": str(script),
                    "GIT_USERNAME": username,
                    "GIT_PASSWORD": password,
                }
            )
        try:
            process = await asyncio.create_subprocess_exec(
                "git",
                *args,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
        except OSError as exc:
            return 127, "", str(exc)
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(), timeout=timeout_seconds
            )
        except TimeoutError:
            process.kill()
            await process.wait()
            return 124, "", "git timeout"
        return (
            int(process.returncode or 0),
            stdout.decode("utf-8", "replace"),
            stderr.decode("utf-8", "replace"),
        )


async def _has_commit(repo_dir: Path, commit: str, *, timeout_seconds: float) -> bool:
    if not REV_RE.match(commit):
        return False
    code, _, _ = await _run_git(
        ["-C", str(repo_dir), "cat-file", "-e", f"{commit}^{{commit}}"],
        timeout_seconds=timeout_seconds,
    )
    return code == 0


async def ensure_mirror_repo(
    account_id: str,
    remote: str | None,
    *,
    commit: str,
    branch: str | None = None,
    settings: Settings,
    username: str | None = None,
    password: str | None = None,
    fetch_refs: list[str] | None = None,
) -> Path | None:
    """取(必要时 fetch)含 ``commit`` 的宿主机 bare mirror;不可用返回 None。"""
    if not settings.snapshot_mirror_enabled or not remote:
        return None
    remote_key = remote_hash(remote)
    if remote_key is None:
        return None
    try:
        path = mirror_repo_path(settings, account_id, remote_key)
    except ValueError:
        return None
    timeout = float(settings.snapshot_git_timeout_seconds)

    lock = _MIRROR_LOCKS.setdefault(str(path), asyncio.Lock())
    async with lock:
        if path.exists() and await _has_commit(path, commit, timeout_seconds=timeout):
            return path

        if not is_remote_allowed(remote):
            return None
        parts = urlsplit(remote)
        host = parts.hostname or ""
        try:
            blocked = await resolve_blocked_addresses(
                host, timeout_seconds=settings.sandbox_egress_dns_timeout_seconds
            )
        except OSError:
            return None
        if blocked:
            return None

        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            code, _, stderr = await _run_git(
                ["init", "--bare", str(path)], timeout_seconds=timeout
            )
            if code != 0:
                logger.warning(
                    "workspace mirror init failed",
                    path=str(path),
                    error=stderr[:300],
                )
                return None

        specs = [item for item in (fetch_refs or []) if item]
        if branch and branch != "HEAD":
            specs.append(f"+refs/heads/{branch}:refs/remotes/origin/{branch}")
        specs.append("+refs/heads/*:refs/remotes/origin/*")
        stderr = ""
        for spec in dict.fromkeys(specs):
            code, _, stderr = await _run_git(
                ["-C", str(path), "fetch", "--no-tags", "--force", remote, spec],
                timeout_seconds=timeout,
                username=username,
                password=password,
            )
            if code == 0 and await _has_commit(path, commit, timeout_seconds=timeout):
                return path
        await _run_git(
            ["-C", str(path), "fetch", "--no-tags", "--force", remote, commit],
            timeout_seconds=timeout,
            username=username,
            password=password,
        )
        if await _has_commit(path, commit, timeout_seconds=timeout):
            return path
        logger.warning(
            "workspace mirror fetch failed", path=str(path), error=stderr[:300]
        )
        return None


async def export_bundle_from_mirror(
    mirror_path: Path,
    commit: str,
    *,
    settings: Settings,
) -> bytes | None:
    """从宿主机 mirror 导出可达 ``commit`` 的 bundle 字节;失败返回 None。

    ``git bundle create`` 要求包含的是 ref 名而不是裸 SHA,因此先建临时 ref
    指向目标 commit,导出后立刻删除(不改变 mirror 的既有分支/标签)。
    """
    if not REV_RE.match(commit):
        return None
    timeout = float(settings.snapshot_git_timeout_seconds)
    temp_ref = f"refs/workspace-restore/{uuid4().hex}"
    code, _, _ = await _run_git(
        ["-C", str(mirror_path), "update-ref", temp_ref, commit],
        timeout_seconds=timeout,
    )
    if code != 0:
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="ws-mirror-bundle-") as tmp:
            out_path = Path(tmp) / "repo.bundle"
            code, _, stderr = await _run_git(
                ["-C", str(mirror_path), "bundle", "create", str(out_path), temp_ref],
                timeout_seconds=timeout,
            )
            if code != 0 or not out_path.exists():
                logger.warning(
                    "workspace mirror bundle export failed",
                    mirror=str(mirror_path),
                    commit=commit,
                    error=stderr[:300],
                )
                return None
            return await asyncio.to_thread(out_path.read_bytes)
    finally:
        await _run_git(
            ["-C", str(mirror_path), "update-ref", "-d", temp_ref],
            timeout_seconds=timeout,
        )
