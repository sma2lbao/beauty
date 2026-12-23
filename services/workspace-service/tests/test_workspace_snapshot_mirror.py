"""宿主机 Git bare mirror 缓存:bundle 导出、远端拉取与地址安全策略。"""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import pytest
import workspace_service.services.workspace_snapshot_mirror as mirror_mod
from workspace_service.core.config import Settings


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout


def _make_repo(path: Path) -> tuple[str, str]:
    path.mkdir(parents=True)
    _git(path, "init", "-q")
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "user.name", "Test")
    (path / "a.txt").write_text("hello", encoding="utf-8")
    _git(path, "add", ".")
    _git(path, "commit", "-qm", "init")
    head = _git(path, "rev-parse", "HEAD").strip()
    branch = _git(path, "rev-parse", "--abbrev-ref", "HEAD").strip()
    return head, branch


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "snapshot_mirror_enabled": True,
        "snapshot_mirror_root": str(tmp_path / "mirrors"),
        "snapshot_git_timeout_seconds": 15,
    }
    values.update(overrides)
    return Settings(_env_file=None, env="dev", **values)


def test_mirror_remote_policy_and_paths(tmp_path: Path) -> None:
    assert mirror_mod.remote_hash("") is None
    assert mirror_mod.remote_hash("https://github.com/o/r.git") is not None
    assert mirror_mod.is_remote_allowed("https://github.com/o/r.git") is True
    assert mirror_mod.is_remote_allowed("http://github.com/o/r.git") is True
    assert mirror_mod.is_remote_allowed("file:///tmp/repo.git") is False
    assert mirror_mod.is_remote_allowed("https://user:pass@github.com/o/r.git") is False
    assert mirror_mod.is_remote_allowed("http://localhost/o/r.git") is False
    assert mirror_mod.is_remote_allowed("git@github.com:o/r.git") is False

    settings = _settings(tmp_path)
    key = mirror_mod.remote_hash("https://github.com/o/r.git")
    assert key is not None
    first = mirror_mod.mirror_repo_path(settings, "acct-1", key)
    second = mirror_mod.mirror_repo_path(settings, "acct-2", key)
    assert first != second
    with pytest.raises(ValueError):
        mirror_mod.mirror_repo_path(settings, "acct-1", "../bad")


async def test_mirror_prefers_existing_cache_and_exports_bundle(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    source = tmp_path / "source"
    head, branch = _make_repo(source)
    remote = "https://github.com/example/repo.git"
    key = mirror_mod.remote_hash(remote)
    assert key is not None
    mirror_path = mirror_mod.mirror_repo_path(settings, "acct-1", key)
    mirror_path.parent.mkdir(parents=True)
    _git(tmp_path, "clone", "-q", "--bare", str(source), str(mirror_path))

    result = await mirror_mod.ensure_mirror_repo(
        "acct-1", remote, commit=head, branch=branch, settings=settings
    )
    assert result == mirror_path
    data = await mirror_mod.export_bundle_from_mirror(
        mirror_path, head, settings=settings
    )
    assert data is not None
    assert len(data) > 0
    # 导出用的临时 ref 必须清理,不污染既有分支/标签
    assert _git(mirror_path, "for-each-ref", "refs/workspace-restore").strip() == ""
    # 非法 revision 直接拒绝
    assert (
        await mirror_mod.export_bundle_from_mirror(
            mirror_path, "not-a-sha!", settings=settings
        )
        is None
    )


async def test_mirror_fetches_and_caches_local_remote(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    source = tmp_path / "source"
    head, branch = _make_repo(source)
    remote = source.as_uri()
    monkeypatch.setattr(mirror_mod, "is_remote_allowed", lambda _remote: True)

    async def _no_blocked(
        host: str, *, timeout_seconds: float = 2.0
    ) -> tuple[str, ...]:
        del host, timeout_seconds
        return ()

    monkeypatch.setattr(mirror_mod, "resolve_blocked_addresses", _no_blocked)

    path = await mirror_mod.ensure_mirror_repo(
        "acct-1", remote, commit=head, branch=branch, settings=settings
    )
    assert path is not None and path.exists()
    # 第二次命中缓存(不再依赖网络)
    assert (
        await mirror_mod.ensure_mirror_repo(
            "acct-1", remote, commit=head, branch=branch, settings=settings
        )
        == path
    )
    data = await mirror_mod.export_bundle_from_mirror(path, head, settings=settings)
    assert data is not None


async def test_mirror_disabled_and_unsafe_targets_return_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    disabled = _settings(tmp_path, snapshot_mirror_enabled=False)
    assert (
        await mirror_mod.ensure_mirror_repo(
            "acct-1",
            "https://github.com/o/r.git",
            commit="abcdef1234",
            settings=disabled,
        )
        is None
    )

    settings = _settings(tmp_path)
    # 策略拒绝:不触发 DNS/网络
    assert (
        await mirror_mod.ensure_mirror_repo(
            "acct-1", "http://localhost/o/r.git", commit="abcdef1234", settings=settings
        )
        is None
    )

    # 解析结果命中私网 → 拒绝 fetch
    async def _blocked(host: str, *, timeout_seconds: float = 2.0) -> tuple[str, ...]:
        del host, timeout_seconds
        return ("127.0.0.1",)

    monkeypatch.setattr(mirror_mod, "resolve_blocked_addresses", _blocked)
    assert (
        await mirror_mod.ensure_mirror_repo(
            "acct-1",
            "https://example.com/o/r.git",
            commit="abcdef1234",
            branch="main",
            settings=settings,
        )
        is None
    )


async def test_mirror_uses_credentials_and_falls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    source = tmp_path / "source"
    head, branch = _make_repo(source)
    remote = source.as_uri()
    monkeypatch.setattr(mirror_mod, "is_remote_allowed", lambda _remote: True)

    async def _no_blocked(host: str, *, timeout_seconds: float = 2.0):
        del host, timeout_seconds
        return ()

    monkeypatch.setattr(mirror_mod, "resolve_blocked_addresses", _no_blocked)
    refspec = f"+refs/heads/{branch}:refs/remotes/origin/{branch}"
    path = await mirror_mod.ensure_mirror_repo(
        "acct-1",
        remote,
        commit=head,
        branch=branch,
        settings=settings,
        username="u",
        password="p",
        fetch_refs=[refspec],
    )
    assert path is not None and path.exists()
    missing = await mirror_mod.ensure_mirror_repo(
        "acct-1",
        remote,
        commit="deadbeef",
        branch=None,
        settings=settings,
        username="u",
        password="p",
        fetch_refs=["refs/heads/missing"],
    )
    assert missing is None


async def test_run_git_handles_oserror_and_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def boom(*args: object, **kwargs: object):
        del args, kwargs
        raise OSError("git missing")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", boom)
    code, _, _ = await mirror_mod._run_git(["status"], timeout_seconds=1)
    assert code == 127

    class _SlowProcess:
        killed = False

        async def communicate(self):
            await asyncio.sleep(10)

        def kill(self) -> None:
            self.killed = True

        async def wait(self) -> int:
            return 0

    async def slow(*args: object, **kwargs: object):
        del args, kwargs
        return _SlowProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", slow)
    code, _, message = await mirror_mod._run_git(["status"], timeout_seconds=0.01)
    assert code == 124
    assert message == "git timeout"


async def test_ensure_mirror_rejects_invalid_or_failing_setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    assert (
        await mirror_mod.ensure_mirror_repo(
            "acct-1", "   ", commit="abcdef1234", settings=settings
        )
        is None
    )

    async def _allowed(host: str, *, timeout_seconds: float = 2.0):
        del host, timeout_seconds
        return ()

    monkeypatch.setattr(mirror_mod, "resolve_blocked_addresses", _allowed)
    original_hash = mirror_mod.remote_hash
    monkeypatch.setattr(mirror_mod, "remote_hash", lambda _remote: "bad")
    assert (
        await mirror_mod.ensure_mirror_repo(
            "acct-1",
            "https://example.com/o/r.git",
            commit="abcdef1234",
            settings=settings,
        )
        is None
    )
    monkeypatch.setattr(mirror_mod, "remote_hash", original_hash)

    async def _dns_down(host: str, *, timeout_seconds: float = 2.0):
        del host, timeout_seconds
        raise OSError("dns down")

    monkeypatch.setattr(mirror_mod, "resolve_blocked_addresses", _dns_down)
    assert (
        await mirror_mod.ensure_mirror_repo(
            "acct-1",
            "https://example.com/o/r.git",
            commit="abcdef1234",
            settings=settings,
        )
        is None
    )

    async def _dns_ok(host: str, *, timeout_seconds: float = 2.0):
        del host, timeout_seconds
        return ()

    monkeypatch.setattr(mirror_mod, "resolve_blocked_addresses", _dns_ok)

    async def _init_fail(*args: object, **kwargs: object):
        del args, kwargs
        return 1, "", "boom"

    monkeypatch.setattr(mirror_mod, "_run_git", _init_fail)
    assert (
        await mirror_mod.ensure_mirror_repo(
            "acct-1",
            "https://example.com/o/r.git",
            commit="abcdef1234",
            settings=settings,
        )
        is None
    )
