"""Git 仓库 checkout:宿主机 mirror → bundle → 本地沙箱 clone 与 dirty 保护。"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from common.errors import AppError, UpstreamError
from database.session import session_scope
from fastapi.testclient import TestClient
from workspace_service.main import create_app
from workspace_service.models.sandbox import SandboxInstance
from workspace_service.services import git_checkout
from workspace_service.services.git_checkout import (
    _branch_ok,
    _checkout_commit,
    _ensure_parent,
    _has_entries,
    _make_bundle,
    _materialize,
    _validate_lease,
    reconcile_scope_repos,
)
from workspace_service.services.git_checkout import (
    _git as _git_cmd,
)
from workspace_service.services.git_lease import GitLease
from workspace_service.services.sandbox_provider import ExecResult
from workspace_service.services.sandbox_provider.local import LocalSandboxProvider
from workspace_service.services.workspace_snapshot_mirror import (
    mirror_repo_path,
    remote_hash,
)

from tests.conftest import _IDP, ACCOUNT, _settings
from tests.support.workspace_snapshots import _expire

REMOTE = "https://github.com/octo/hello.git"
TENANT = "t-1"


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def _make_repo(path: Path, content: str = "hello") -> tuple[str, str]:
    path.mkdir(parents=True)
    _git(path, "init", "-q")
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "user.name", "Test")
    (path / "a.txt").write_text(content, encoding="utf-8")
    _git(path, "add", ".")
    _git(path, "commit", "-qm", "init")
    return _git(path, "rev-parse", "HEAD"), _git(
        path, "rev-parse", "--abbrev-ref", "HEAD"
    )


def _seed_mirror(settings, source: Path, commit: str) -> None:
    key = remote_hash(REMOTE)
    assert key is not None
    mirror = mirror_repo_path(settings, TENANT, key)
    if not mirror.exists():
        mirror.parent.mkdir(parents=True, exist_ok=True)
        _git(mirror.parent, "clone", "-q", "--bare", str(source), str(mirror))
    else:
        _git(mirror, "fetch", "-q", str(source), "main")


def _lease(commit: str, branch: str = "main") -> GitLease:
    return GitLease(
        provider="github",
        repository="octo/hello",
        remote_url=REMOTE,
        username="",
        password="",
        resolved_commit=commit,
        branch=branch,
        base_commit=commit,
        fetch_refs=("main",),
    )


class FakeLeaseClient:
    def __init__(self, lease: GitLease) -> None:
        self._lease = lease

    async def lease(self, account_id: str, **kwargs):
        del account_id, kwargs
        return self._lease

    async def aclose(self) -> None:
        return None


class _MappingLocalProvider(LocalSandboxProvider):
    async def exec(self, name: str, argv: list[str], **kwargs: Any):
        mapped = [
            str(self._host_path(name, item))
            if item in ("/workspace", "/tmp")
            or item.startswith("/workspace/")
            or item.startswith("/tmp/")
            else item
            for item in argv
        ]
        return await super().exec(name, mapped, **kwargs)


def _client(tmp_path: Path, source: Path, commit: str) -> tuple[TestClient, object]:
    settings = _settings(
        tmp_path,
        snapshot_mirror_enabled=True,
        snapshot_mirror_root=str(tmp_path / "mirrors"),
    )
    _seed_mirror(settings, source, commit)
    provider = _MappingLocalProvider(root=str(tmp_path / "sandboxes"))
    app = create_app(
        settings,
        token_verifier=_IDP.verifier(),
        sandbox_provider=provider,
        git_lease_client=FakeLeaseClient(_lease(commit)),
    )
    return TestClient(app), settings


def test_put_git_repo_clones_into_sandbox(tmp_path: Path) -> None:
    source = tmp_path / "source"
    commit, branch = _make_repo(source)
    app, _settings_obj = _client(tmp_path, source, commit)
    with app as client:
        ensured = client.post(
            "/v1/sandboxes:ensure",
            headers=ACCOUNT,
            json={"scope_key": "conversation:git-ok"},
        )
        assert ensured.status_code in (200, 201), ensured.text
        sandbox = ensured.json()["sandbox"]
        response = client.put(
            "/v1/git-repos",
            headers=ACCOUNT,
            json={
                "scope_key": "conversation:git-ok",
                "provider": "github",
                "repository": "octo/hello",
                "ref": branch,
                "path": "/workspace",
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["resolved_commit"] == commit
        assert body["status"] == "ready"
        workspace = tmp_path / "sandboxes" / sandbox["name"] / "workspace"
        assert (workspace / "a.txt").read_text(encoding="utf-8") == "hello"
        assert (workspace / ".git").is_dir()
        again = client.put(
            "/v1/git-repos",
            headers=ACCOUNT,
            json={
                "scope_key": "conversation:git-ok",
                "provider": "github",
                "repository": "octo/hello",
                "ref": branch,
            },
        )
        assert again.status_code == 200, again.text


def test_sync_refuses_to_overwrite_dirty_repo(tmp_path: Path) -> None:
    source = tmp_path / "source"
    commit, branch = _make_repo(source)
    app, _ = _client(tmp_path, source, commit)
    with app as client:
        ensured = client.post(
            "/v1/sandboxes:ensure",
            headers=ACCOUNT,
            json={"scope_key": "conversation:git-dirty"},
        )
        sandbox = ensured.json()["sandbox"]
        first = client.put(
            "/v1/git-repos",
            headers=ACCOUNT,
            json={
                "scope_key": "conversation:git-dirty",
                "repository": "octo/hello",
                "ref": branch,
            },
        )
        assert first.status_code == 200, first.text
        workspace = tmp_path / "sandboxes" / sandbox["name"] / "workspace"
        (workspace / "a.txt").write_text("dirty", encoding="utf-8")
        (source / "a.txt").write_text("next", encoding="utf-8")
        _git(source, "commit", "-qam", "two")
        commit2 = _git(source, "rev-parse", "HEAD")
        client.app.state.git_lease_client._lease = _lease(commit2)
        synced = client.post(
            "/v1/git-repos:sync",
            headers=ACCOUNT,
            json={"scope_key": "conversation:git-dirty", "ref": branch},
        )
        assert synced.status_code == 409, synced.text
        assert synced.json()["code"] == "workspace.repo_dirty"


def test_put_git_repo_rejects_non_repo_path(tmp_path: Path) -> None:
    source = tmp_path / "source"
    commit, branch = _make_repo(source)
    app, _ = _client(tmp_path, source, commit)
    with app as client:
        ensured = client.post(
            "/v1/sandboxes:ensure",
            headers=ACCOUNT,
            json={"scope_key": "conversation:git-conflict"},
        )
        sandbox = ensured.json()["sandbox"]
        workspace = tmp_path / "sandboxes" / sandbox["name"] / "workspace"
        (workspace / "notes.txt").write_text("keep", encoding="utf-8")
        response = client.put(
            "/v1/git-repos",
            headers=ACCOUNT,
            json={
                "scope_key": "conversation:git-conflict",
                "repository": "octo/hello",
                "ref": branch,
            },
        )
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "workspace.repo_path_conflict"
        assert (workspace / "notes.txt").read_text(encoding="utf-8") == "keep"


def test_sync_updates_clean_repo_and_list(tmp_path: Path) -> None:
    source = tmp_path / "source"
    commit, branch = _make_repo(source)
    app, settings = _client(tmp_path, source, commit)
    with app as client:
        ensured = client.post(
            "/v1/sandboxes:ensure",
            headers=ACCOUNT,
            json={"scope_key": "conversation:git-sync"},
        )
        sandbox = ensured.json()["sandbox"]
        first = client.put(
            "/v1/git-repos",
            headers=ACCOUNT,
            json={
                "scope_key": "conversation:git-sync",
                "repository": "octo/hello",
                "ref": branch,
            },
        )
        assert first.status_code == 200, first.text
        (source / "a.txt").write_text("next", encoding="utf-8")
        _git(source, "commit", "-qam", "two")
        commit2 = _git(source, "rev-parse", "HEAD")
        _seed_mirror(settings, source, commit2)
        client.app.state.git_lease_client._lease = _lease(commit2)
        synced = client.post(
            "/v1/git-repos:sync",
            headers=ACCOUNT,
            json={"scope_key": "conversation:git-sync", "ref": branch},
        )
        assert synced.status_code == 200, synced.text
        assert synced.json()["resolved_commit"] == commit2
        workspace = tmp_path / "sandboxes" / sandbox["name"] / "workspace"
        assert (workspace / "a.txt").read_text(encoding="utf-8") == "next"
        listed = client.get(
            "/v1/git-repos",
            headers=ACCOUNT,
            params={"scope_key": "conversation:git-sync"},
        )
        assert listed.status_code == 200, listed.text
        assert [item["resolved_commit"] for item in listed.json()] == [commit2]


def test_put_git_repo_rejects_too_large_bundle(tmp_path: Path) -> None:
    source = tmp_path / "source"
    commit, branch = _make_repo(source)
    app, _ = _client(tmp_path, source, commit)
    with app as client:
        client.post(
            "/v1/sandboxes:ensure",
            headers=ACCOUNT,
            json={"scope_key": "conversation:git-big"},
        )
        client.app.state.settings.git_bundle_max_bytes = 1
        response = client.put(
            "/v1/git-repos",
            headers=ACCOUNT,
            json={
                "scope_key": "conversation:git-big",
                "repository": "octo/hello",
                "ref": branch,
            },
        )
    assert response.status_code == 413, response.text
    assert response.json()["code"] == "workspace.repo_too_large"


async def test_rebuild_reconciles_repo_from_mirror(tmp_path: Path) -> None:
    source = tmp_path / "source"
    commit, branch = _make_repo(source)
    app, _ = _client(tmp_path, source, commit)
    with app as client:
        ensured = client.post(
            "/v1/sandboxes:ensure",
            headers=ACCOUNT,
            json={"scope_key": "conversation:git-rebuild"},
        )
        sandbox = ensured.json()["sandbox"]
        first = client.put(
            "/v1/git-repos",
            headers=ACCOUNT,
            json={
                "scope_key": "conversation:git-rebuild",
                "repository": "octo/hello",
                "ref": branch,
            },
        )
        assert first.status_code == 200, first.text

        await _expire(client, sandbox["id"])
        rebuilt = client.post(
            "/v1/sandboxes:ensure",
            headers=ACCOUNT,
            json={"scope_key": "conversation:git-rebuild"},
        )
        assert rebuilt.status_code in (200, 201), rebuilt.text
        assert rebuilt.json()["created"] is True
        name = rebuilt.json()["sandbox"]["name"]
        workspace = tmp_path / "sandboxes" / name / "workspace"
        assert (workspace / "a.txt").read_text(encoding="utf-8") == "hello"
        assert (workspace / ".git").is_dir()


def test_git_checkout_validation_helpers() -> None:
    base = _lease("a" * 40)
    assert _branch_ok("main") is True
    assert _branch_ok("-bad") is False
    assert _branch_ok("a..b") is False
    assert _branch_ok("bad/") is False
    with pytest.raises(AppError) as bad_remote:
        _validate_lease(replace(base, remote_url="file:///etc/repo.git"))
    assert bad_remote.value.code == "workspace.repo_remote_invalid"
    with pytest.raises(AppError) as insecure:
        _validate_lease(
            replace(base, remote_url="http://github.com/o/r.git", password="tok")
        )
    assert insecure.value.code == "workspace.repo_remote_insecure"


def test_sync_missing_binding_is_404(tmp_path: Path) -> None:
    source = tmp_path / "source"
    commit, _ = _make_repo(source)
    app, _ = _client(tmp_path, source, commit)
    with app as client:
        response = client.post(
            "/v1/git-repos:sync",
            headers=ACCOUNT,
            json={"scope_key": "conversation:none"},
        )
    assert response.status_code == 404, response.text
    assert response.json()["code"] == "workspace.git_repo_not_found"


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

    monkeypatch.setattr(git_checkout, "ensure_mirror_repo", _no_mirror)
    with pytest.raises(UpstreamError) as fetch_failed:
        await _make_bundle("t-1", _lease("a" * 40), settings)
    assert fetch_failed.value.code == "workspace.repo_fetch_failed"


def test_put_git_repo_requires_sandbox_and_lease_client(tmp_path: Path) -> None:
    source = tmp_path / "source"
    commit, branch = _make_repo(source)
    app, _ = _client(tmp_path, source, commit)
    with app as client:
        missing = client.put(
            "/v1/git-repos",
            headers=ACCOUNT,
            json={
                "scope_key": "conversation:no-sandbox",
                "repository": "octo/hello",
                "ref": branch,
            },
        )
        assert missing.status_code == 404, missing.text
        client.post(
            "/v1/sandboxes:ensure",
            headers=ACCOUNT,
            json={"scope_key": "conversation:no-client"},
        )
        client.app.state.git_lease_client = None
        no_client = client.put(
            "/v1/git-repos",
            headers=ACCOUNT,
            json={
                "scope_key": "conversation:no-client",
                "repository": "octo/hello",
                "ref": branch,
            },
        )
    assert no_client.status_code == 502, no_client.text
    assert no_client.json()["code"] == "connector.client_unavailable"


async def test_reconcile_records_repo_failure(tmp_path: Path) -> None:
    source = tmp_path / "source"
    commit, branch = _make_repo(source)
    app, _ = _client(tmp_path, source, commit)
    with app as client:
        ensured = client.post(
            "/v1/sandboxes:ensure",
            headers=ACCOUNT,
            json={"scope_key": "conversation:git-reconcile-fail"},
        )
        sandbox = ensured.json()["sandbox"]
        response = client.put(
            "/v1/git-repos",
            headers=ACCOUNT,
            json={
                "scope_key": "conversation:git-reconcile-fail",
                "repository": "octo/hello",
                "ref": branch,
            },
        )
        assert response.status_code == 200, response.text
        workspace = tmp_path / "sandboxes" / sandbox["name"] / "workspace"
        shutil.rmtree(workspace / ".git")
        (workspace / "keep.txt").write_text("keep", encoding="utf-8")
        async with session_scope(client.app.state.session_factory) as session:
            record = await session.get(SandboxInstance, sandbox["id"])
            assert record is not None
            warnings = await reconcile_scope_repos(
                session,
                "t-1",
                "conversation:git-reconcile-fail",
                record,
                client.app.state.sandbox_provider,
                client.app.state.settings,
                client.app.state.git_lease_client,
            )
        assert warnings == ["repo_reconcile_failed:/workspace:ConflictError"]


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
    sandbox = SimpleNamespace(external_name="s")
    monkeypatch.setattr(git_checkout, "_make_bundle", _fake_bundle)
    for mode, code in (
        ("write", "workspace.repo_transfer_failed"),
        ("init", "workspace.repo_checkout_failed"),
        ("fetch", "workspace.repo_checkout_failed"),
        ("missing", "workspace.repo_checkout_failed"),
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
