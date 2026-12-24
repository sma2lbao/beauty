"""Git checkout helper/error-path unit tests."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from common.errors import UpstreamError
from workspace_service.services import git_checkout
from workspace_service.services.git_checkout import _make_bundle, _materialize
from workspace_service.services.git_checkout_ops import (
    _checkout_commit,
    _ensure_parent,
    _has_entries,
)
from workspace_service.services.git_checkout_ops import _git as _git_cmd
from workspace_service.services.sandbox_provider import ExecResult

from tests.conftest import _settings
from tests.test_git_checkout import _lease


class _ExecProvider:
    def __init__(self, *, fail: bool = False, exit_code: int = 0) -> None:
        self.fail = fail
        self.exit_code = exit_code
        self.calls: list[list[str]] = []

    async def exec(self, name: str, argv: list[str], **kwargs: Any):
        del name, kwargs
        self.calls.append(argv)
        if self.fail:
            raise RuntimeError("boom")
        return ExecResult(self.exit_code, "", "", 1, False)


async def test_git_helpers_handle_provider_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    failing = _ExecProvider(fail=True)
    assert (
        await _git_cmd(failing, "x", "/workspace", ["rev-parse", "HEAD"], settings)
        is None
    )
    assert await _has_entries(failing, "x", "/workspace", settings) is False
    recording = _ExecProvider()
    await _ensure_parent(recording, "x", "/workspace/a/repo", settings)
    assert any(argv[:2] == ["mkdir", "-p"] for argv in recording.calls)
    with pytest.raises(UpstreamError):
        await _checkout_commit(
            _ExecProvider(exit_code=1),
            "x",
            "/workspace",
            "a" * 40,
            None,
            settings,
        )


async def _no_mirror(*args: Any, **kwargs: Any) -> None:
    del args, kwargs


async def _some_mirror(*args: Any, **kwargs: Any) -> Path:
    del args, kwargs
    return Path("mirror")


async def _no_bundle(*args: Any, **kwargs: Any) -> None:
    del args, kwargs


async def test_make_bundle_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    lease = _lease("a" * 40)
    monkeypatch.setattr(git_checkout, "ensure_mirror_repo", _no_mirror)
    with pytest.raises(UpstreamError) as fetch_failed:
        await _make_bundle("t-1", lease, settings)
    assert fetch_failed.value.code == "workspace.repo_fetch_failed"
    monkeypatch.setattr(git_checkout, "ensure_mirror_repo", _some_mirror)
    monkeypatch.setattr(git_checkout, "export_bundle_from_mirror", _no_bundle)
    with pytest.raises(UpstreamError) as bundle_failed:
        await _make_bundle("t-1", lease, settings)
    assert bundle_failed.value.code == "workspace.repo_bundle_failed"


class _MaterializeProvider:
    def __init__(self, mode: str) -> None:
        self.mode = mode

    async def write_file(self, name: str, path: str, data: bytes) -> None:
        del name, path, data
        if self.mode == "write":
            raise RuntimeError("write failed")

    async def exec(self, name: str, argv: list[str], **kwargs: Any):
        del name, kwargs
        if argv[0] == "find":
            return ExecResult(0, "", "", 1, False)
        if "rev-parse" in argv:
            return ExecResult(128, "", "", 1, False)
        if "init" in argv:
            return ExecResult(1 if self.mode == "init" else 0, "", "", 1, False)
        if "fetch" in argv:
            return ExecResult(1 if self.mode == "fetch" else 0, "", "", 1, False)
        if "cat-file" in argv:
            return ExecResult(1 if self.mode == "missing" else 0, "", "", 1, False)
        return ExecResult(0, "", "", 1, False)


async def _fake_bundle(*args: Any, **kwargs: Any) -> bytes:
    del args, kwargs
    return b"bundle"


async def test_materialize_error_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    sandbox = SimpleNamespace(external_name="s", network="allowlist")
    for mode, code in (
        ("init", "workspace.repo_checkout_failed"),
        ("fetch", "workspace.repo_fetch_failed"),
        ("missing", "workspace.repo_fetch_failed"),
    ):
        with pytest.raises(UpstreamError) as excinfo:
            await _materialize(
                sandbox,
                _MaterializeProvider(mode),
                settings,
                "t-1",
                "/workspace",
                _lease("a" * 40),
            )
        assert excinfo.value.code == code


async def test_materialize_mirror_bundle_write_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """mirror 路径(local/测试)仍保留 bundle 写入失败的错误映射。"""
    settings = _settings(tmp_path, snapshot_mirror_enabled=True)
    sandbox = SimpleNamespace(external_name="s")
    monkeypatch.setattr(git_checkout, "_make_bundle", _fake_bundle)
    with pytest.raises(UpstreamError) as excinfo:
        await _materialize(
            sandbox,
            _MaterializeProvider("write"),
            settings,
            "t-1",
            "/workspace",
            _lease("a" * 40),
        )
    assert excinfo.value.code == "workspace.repo_transfer_failed"


class _RemoteProvider:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict[str, str] | None]] = []

    async def exec(self, name: str, argv: list[str], **kwargs: Any):
        del name
        self.calls.append((argv, kwargs.get("env")))
        if argv[0] == "find":
            return ExecResult(0, "", "", 1, False)
        if "rev-parse" in argv:
            return ExecResult(128, "", "", 1, False)
        return ExecResult(0, "", "", 1, False)


async def test_materialize_clones_in_sandbox_with_transient_credentials(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    sandbox = SimpleNamespace(external_name="s", network="allowlist")
    provider = _RemoteProvider()
    lease = replace(_lease("a" * 40), password="tok-123")
    already, size = await _materialize(
        sandbox, provider, settings, "t-1", "/workspace", lease
    )
    assert (already, size) == (False, 0)
    fetches = [(argv, env) for argv, env in provider.calls if "fetch" in argv]
    assert fetches
    argv, env = fetches[0]
    assert "credential.helper=" in argv
    assert env is not None
    assert env["BEAUTY_GIT_PASSWORD"] == "tok-123"
    for call, _env in provider.calls:
        assert "tok-123" not in " ".join(call)


async def test_materialize_remote_rejects_deny_network(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    sandbox = SimpleNamespace(external_name="s", network="deny")
    with pytest.raises(UpstreamError) as excinfo:
        await _materialize(
            sandbox,
            _RemoteProvider(),
            settings,
            "t-1",
            "/workspace",
            _lease("a" * 40),
        )
    assert excinfo.value.code == "workspace.repo_fetch_failed"
