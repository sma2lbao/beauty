"""会话工作区快照:archive/git_overlay checkpoint、重建后自动恢复与隔离。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from database.session import session_scope
from fastapi.testclient import TestClient
from sqlalchemy import select
from workspace_service.models.sandbox import SandboxInstance
from workspace_service.models.snapshot import WorkspaceSnapshot
from workspace_service.services.workspace_snapshots import (
    purge_expired_snapshots,
    purge_orphan_snapshots,
)

from tests.conftest import ACCOUNT, OTHER, FakeSandboxProvider


def _ensure(
    client: TestClient, scope_key: str, headers: dict[str, str] = ACCOUNT
) -> dict[str, Any]:
    response = client.post(
        "/v1/sandboxes:ensure",
        json={"kind": "generic", "scope_key": scope_key},
        headers=headers,
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def _checkpoint(client: TestClient, scope_key: str, **extra: Any) -> Any:
    return client.post(
        "/v1/workspace-snapshots:checkpoint",
        json={"scope_key": scope_key, **extra},
        headers=ACCOUNT,
    )


async def _expire(client: TestClient, sandbox_id: str) -> None:
    factory = client.app.state.session_factory
    async with session_scope(factory) as session:
        record = await session.get(SandboxInstance, sandbox_id)
        assert record is not None
        record.expires_at = datetime.now(UTC) - timedelta(seconds=5)


def _add_file(
    provider: FakeSandboxProvider,
    name: str,
    path: str,
    data: bytes,
    *,
    modified: float = 1.0,
) -> None:
    provider.add_entry(name, path, "file", size=len(data), modified=modified)
    provider.files.setdefault(name, {})[path] = data


async def _age_snapshot(client: TestClient, scope_key: str, *, days: int) -> None:
    factory = client.app.state.session_factory
    async with session_scope(factory) as session:
        record = await session.scalar(
            select(WorkspaceSnapshot).where(WorkspaceSnapshot.scope_key == scope_key)
        )
        assert record is not None
        record.updated_at = datetime.now(UTC) - timedelta(days=days)
        record.expires_at = datetime.now(UTC) - timedelta(days=1)


async def _purge_expired(
    client: TestClient,
    *,
    retention_days: int = 30,
    limit: int = 100,
    dry_run: bool = False,
) -> int:
    async with session_scope(client.app.state.session_factory) as session:
        return await purge_expired_snapshots(
            session,
            client.app.state.artifact_store,
            retention_days=retention_days,
            limit=limit,
            dry_run=dry_run,
        )


async def _purge_orphans(
    client: TestClient, *, limit: int = 100, dry_run: bool = False
) -> int:
    async with session_scope(client.app.state.session_factory) as session:
        return await purge_orphan_snapshots(
            session,
            client.app.state.artifact_store,
            limit=limit,
            dry_run=dry_run,
        )


def _object_files(tmp_path) -> list:
    root = tmp_path / "objects"
    return [path for path in root.rglob("*") if path.is_file()]


def test_checkpoint_archive_and_restore_after_rebuild(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    first = _ensure(client, "conversation:c1")
    sandbox = first["sandbox"]
    assert first["created"] is True
    _add_file(
        sandbox_provider,
        sandbox["name"],
        "/workspace/snake.html",
        b"<!DOCTYPE html><html><body>snake</body></html>",
    )
    _add_file(sandbox_provider, sandbox["name"], "/workspace/notes.txt", b"hello")

    checked = _checkpoint(client, "conversation:c1", run_id="r1")
    assert checked.status_code == 200, checked.text
    meta = checked.json()
    assert meta["mode"] == "archive"
    assert meta["entry_count"] == 2
    assert meta["truncated"] is False
    assert {item["path"] for item in meta["manifest"]} == {
        "/workspace/notes.txt",
        "/workspace/snake.html",
    }
    assert meta["version"] == 1

    # 模拟沙箱过期回收 → ensure 重建新 runtime → 自动恢复文件
    import asyncio

    asyncio.run(_expire(client, sandbox["id"]))
    rebuilt = _ensure(client, "conversation:c1")
    assert rebuilt["created"] is True
    new_sandbox = rebuilt["sandbox"]
    assert new_sandbox["name"] != sandbox["name"]
    files = sandbox_provider.files.get(new_sandbox["name"], {})
    assert files["/workspace/snake.html"] == (
        b"<!DOCTYPE html><html><body>snake</body></html>"
    )
    assert files["/workspace/notes.txt"] == b"hello"

    # 再 checkpoint:版本递增
    again = _checkpoint(client, "conversation:c1", run_id="r2")
    assert again.status_code == 200
    assert again.json()["version"] == 2

    fetched = client.get(
        "/v1/workspace-snapshots",
        params={"scope_key": "conversation:c1"},
        headers=ACCOUNT,
    )
    assert fetched.status_code == 200
    assert fetched.json()["version"] == 2


def test_checkpoint_replaces_old_object_and_sets_expiry(
    client: TestClient, sandbox_provider: FakeSandboxProvider, tmp_path
) -> None:
    sandbox = _ensure(client, "conversation:replace")["sandbox"]
    _add_file(sandbox_provider, sandbox["name"], "/workspace/a.txt", b"one")

    first = _checkpoint(client, "conversation:replace")
    assert first.status_code == 200, first.text
    assert first.json()["expires_at"] is not None
    assert [path.name for path in _object_files(tmp_path)] == ["v1.tar.gz"]

    _add_file(sandbox_provider, sandbox["name"], "/workspace/b.txt", b"two")
    second = _checkpoint(client, "conversation:replace")
    assert second.status_code == 200, second.text
    assert second.json()["version"] == 2
    # 旧版本对象在写新对象成功后删除,不留下孤儿
    assert [path.name for path in _object_files(tmp_path)] == ["v2.tar.gz"]


def test_checkpoint_skips_ignored_directories(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    sandbox = _ensure(client, "conversation:c2")["sandbox"]
    name = sandbox["name"]
    _add_file(sandbox_provider, name, "/workspace/app.js", b"console.log(1)")
    _add_file(sandbox_provider, name, "/workspace/node_modules/pkg/index.js", b"x")
    sandbox_provider.add_entry(name, "/workspace/node_modules", "dir")

    meta = _checkpoint(client, "conversation:c2").json()

    assert [item["path"] for item in meta["manifest"]] == ["/workspace/app.js"]


def test_checkpoint_requires_running_sandbox(client: TestClient) -> None:
    missing = _checkpoint(client, "conversation:missing")
    assert missing.status_code == 404
    assert missing.json()["code"] == "sandbox.not_found"

    sandbox = _ensure(client, "conversation:stopped")["sandbox"]
    import asyncio

    asyncio.run(_expire(client, sandbox["id"]))
    # 过期沙箱 ensure 前直接 checkpoint:按 expired 语义返回 409
    expired = _checkpoint(client, "conversation:stopped")
    assert expired.status_code == 409


def test_snapshot_is_account_isolated(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    sandbox = _ensure(client, "conversation:shared")["sandbox"]
    _add_file(sandbox_provider, sandbox["name"], "/workspace/a.txt", b"secret")
    assert _checkpoint(client, "conversation:shared").status_code == 200

    # 另一个账号同 scope_key:不得恢复前者的快照
    other = _ensure(client, "conversation:shared", headers=OTHER)
    assert other["created"] is True
    assert sandbox_provider.files.get(other["sandbox"]["name"], {}) == {}

    fetched = client.get(
        "/v1/workspace-snapshots",
        params={"scope_key": "conversation:shared"},
        headers=OTHER,
    )
    assert fetched.status_code == 404


def test_delete_workspace_cascades_snapshots(
    client: TestClient, sandbox_provider: FakeSandboxProvider, tmp_path
) -> None:
    doomed = client.post(
        "/v1/workspaces", json={"name": "临时快照"}, headers=ACCOUNT
    ).json()
    kept = client.post(
        "/v1/workspaces", json={"name": "保留快照"}, headers=ACCOUNT
    ).json()

    for scope_key, workspace in (
        ("conversation:doomed", doomed),
        ("conversation:kept", kept),
    ):
        sandbox = _ensure(client, scope_key)["sandbox"]
        _add_file(sandbox_provider, sandbox["name"], "/workspace/a.txt", b"data")
        assert (
            _checkpoint(client, scope_key, workspace_id=workspace["id"]).status_code
            == 200
        )
    assert len(_object_files(tmp_path)) == 2

    deleted = client.delete(f"/v1/workspaces/{doomed['id']}", headers=ACCOUNT)
    assert deleted.status_code == 204

    gone = client.get(
        "/v1/workspace-snapshots",
        params={"scope_key": "conversation:doomed"},
        headers=ACCOUNT,
    )
    assert gone.status_code == 404
    still = client.get(
        "/v1/workspace-snapshots",
        params={"scope_key": "conversation:kept"},
        headers=ACCOUNT,
    )
    assert still.status_code == 200
    assert len(_object_files(tmp_path)) == 1


def test_purge_expired_snapshots_removes_rows_and_objects(
    client: TestClient, sandbox_provider: FakeSandboxProvider, tmp_path
) -> None:
    for scope_key, filename in (
        ("conversation:old", "/workspace/old.txt"),
        ("conversation:fresh", "/workspace/fresh.txt"),
    ):
        sandbox = _ensure(client, scope_key)["sandbox"]
        _add_file(sandbox_provider, sandbox["name"], filename, b"data")
        assert _checkpoint(client, scope_key).status_code == 200
    assert len(_object_files(tmp_path)) == 2

    import asyncio

    asyncio.run(_age_snapshot(client, "conversation:old", days=40))

    # 保留期 0 = 关闭自动清理
    assert asyncio.run(_purge_expired(client, retention_days=0)) == 0
    # dry-run 只计数不动数据
    assert asyncio.run(_purge_expired(client, retention_days=30, dry_run=True)) == 1
    assert (
        client.get(
            "/v1/workspace-snapshots",
            params={"scope_key": "conversation:old"},
            headers=ACCOUNT,
        ).status_code
        == 200
    )

    removed = asyncio.run(_purge_expired(client, retention_days=30))
    assert removed == 1
    assert (
        client.get(
            "/v1/workspace-snapshots",
            params={"scope_key": "conversation:old"},
            headers=ACCOUNT,
        ).status_code
        == 404
    )
    assert (
        client.get(
            "/v1/workspace-snapshots",
            params={"scope_key": "conversation:fresh"},
            headers=ACCOUNT,
        ).status_code
        == 200
    )
    assert len(_object_files(tmp_path)) == 1


def test_purge_orphan_snapshots_removes_deleted_workspace_refs(
    client: TestClient, sandbox_provider: FakeSandboxProvider, tmp_path
) -> None:
    default = client.get("/v1/workspaces/default", headers=ACCOUNT).json()
    for scope_key, workspace_id in (
        ("conversation:orphan", "missing-workspace"),
        ("conversation:alive", default["id"]),
    ):
        sandbox = _ensure(client, scope_key)["sandbox"]
        _add_file(sandbox_provider, sandbox["name"], "/workspace/a.txt", b"data")
        assert (
            _checkpoint(client, scope_key, workspace_id=workspace_id).status_code == 200
        )

    import asyncio

    assert asyncio.run(_purge_orphans(client, dry_run=True)) == 1
    removed = asyncio.run(_purge_orphans(client))
    assert removed == 1
    assert (
        client.get(
            "/v1/workspace-snapshots",
            params={"scope_key": "conversation:orphan"},
            headers=ACCOUNT,
        ).status_code
        == 404
    )
    assert (
        client.get(
            "/v1/workspace-snapshots",
            params={"scope_key": "conversation:alive"},
            headers=ACCOUNT,
        ).status_code
        == 200
    )
    assert len(_object_files(tmp_path)) == 1


def _install_git_fake(
    provider: FakeSandboxProvider,
    *,
    head: str = "fedcba0987654321",
    base: str | None = "1234567890abcdef",
    remote: str = "https://github.com/o/r.git",
    bundle_bytes: bytes = b"BUNDLE-BYTES",
    changed: tuple[str, ...] = ("snake.html",),
    calls: list[tuple[str, list[str]]] | None = None,
) -> None:
    """零网络 git 替身:模拟 rev-parse/bundle/diff 并记录命令序列。"""
    from workspace_service.services.sandbox_provider import ExecResult

    async def fake_exec(
        sandbox_name: str,
        argv: list[str],
        *,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        timeout_seconds: int | None = None,
    ):
        del cwd, env, stdin, timeout_seconds
        if calls is not None:
            calls.append((sandbox_name, list(argv)))
        if argv[0] == "find":
            return ExecResult(0, "/workspace/repo/.git\n", "", 1, False)
        if argv[0] == "git":
            if "config" in argv and "--get" in argv:
                return ExecResult(0, remote + "\n" if remote else "", "", 1, False)
            if "rev-parse" in argv:
                if "--abbrev-ref" in argv:
                    return ExecResult(0, "main\n", "", 1, False)
                if "--verify" in argv:
                    return ExecResult(0, base + "\n" if base else "", "", 1, False)
                if "HEAD" in argv:
                    return ExecResult(0, head + "\n", "", 1, False)
            if "rev-list" in argv:
                ahead = "1" if base and head != base else "0"
                return ExecResult(0, ahead + "\n", "", 1, False)
            if "diff" in argv:
                text = "".join(item + "\0" for item in changed)
                return ExecResult(0, text, "", 1, False)
            if "ls-files" in argv:
                return ExecResult(0, "", "", 1, False)
            if "bundle" in argv and "create" in argv:
                target = argv[argv.index("create") + 1]
                provider.files.setdefault(sandbox_name, {})[target] = bundle_bytes
                return ExecResult(0, "", "", 1, False)
        if argv[0] == "rm" and "-f" in argv:
            provider.files.get(sandbox_name, {}).pop(argv[-1], None)
        return ExecResult(0, "", "", 1, False)

    provider.exec = fake_exec  # type: ignore[method-assign]


async def test_git_overlay_bundles_local_commits_and_restores(
    client: TestClient, sandbox_provider: FakeSandboxProvider, tmp_path
) -> None:
    sandbox = _ensure(client, "conversation:git-inc")["sandbox"]
    name = sandbox["name"]
    _add_file(sandbox_provider, name, "/workspace/repo/snake.html", b"<html>v1</html>")
    calls: list[tuple[str, list[str]]] = []
    _install_git_fake(sandbox_provider, bundle_bytes=b"INC-BUNDLE", calls=calls)

    response = _checkpoint(client, "conversation:git-inc", run_id="r-git-inc")
    assert response.status_code == 200, response.text
    meta = response.json()
    repo_item = meta["repos"][0]
    assert repo_item["base_commit"] == "1234567890abcdef"
    assert repo_item["head_commit"] == "fedcba0987654321"
    assert repo_item["ahead"] == 1
    assert len(repo_item["remote_hash"]) == 16
    assert repo_item["bundle_base"] == "1234567890abcdef"
    assert repo_item["bundle_key"].endswith("/fedcba0987654321.bundle")
    assert repo_item["bundle_size"] == len(b"INC-BUNDLE")
    assert not any(
        warning.startswith("local_commits_not_restorable")
        for warning in meta["warnings"]
    )
    # tar.gz + 增量 bundle 两个对象
    assert len(_object_files(tmp_path)) == 2

    calls.clear()
    await _expire(client, sandbox["id"])
    rebuilt = _ensure(client, "conversation:git-inc")
    assert rebuilt["created"] is True
    new_name = rebuilt["sandbox"]["name"]
    argvs = [argv for sandbox_name, argv in calls if sandbox_name == new_name]
    assert any(
        argv[:2] == ["git", "clone"]
        and "--filter=blob:none" in argv
        and "https://github.com/o/r.git" in argv
        for argv in argvs
    )
    assert any("checkout" in argv and argv[-1] == "1234567890abcdef" for argv in argvs)
    assert any("fetch" in argv and argv[-1] == "HEAD" for argv in argvs)
    assert any("checkout" in argv and argv[-1] == "fedcba0987654321" for argv in argvs)
    restored = sandbox_provider.files.get(new_name, {})
    assert restored["/workspace/repo/snake.html"] == b"<html>v1</html>"

    # 过期清理同时删掉 tar.gz 与 bundle 对象(不留下 bundle 孤儿)
    await _age_snapshot(client, "conversation:git-inc", days=40)
    assert await _purge_expired(client, retention_days=30) == 1
    assert _object_files(tmp_path) == []


async def test_git_overlay_full_bundle_restores_without_remote(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    sandbox = _ensure(client, "conversation:git-offline")["sandbox"]
    name = sandbox["name"]
    _add_file(sandbox_provider, name, "/workspace/repo/main.py", b"print(1)")
    calls: list[tuple[str, list[str]]] = []
    _install_git_fake(
        sandbox_provider,
        remote="",
        base=None,
        head="abc123456789",
        bundle_bytes=b"FULL-BUNDLE",
        changed=("main.py",),
        calls=calls,
    )
    response = _checkpoint(client, "conversation:git-offline")
    assert response.status_code == 200, response.text
    repo_item = response.json()["repos"][0]
    assert repo_item["base_commit"] is None
    assert repo_item["bundle_base"] is None
    assert repo_item["bundle_key"].endswith("/abc123456789.bundle")

    calls.clear()
    await _expire(client, sandbox["id"])
    rebuilt = _ensure(client, "conversation:git-offline")
    new_name = rebuilt["sandbox"]["name"]
    argvs = [argv for sandbox_name, argv in calls if sandbox_name == new_name]
    assert not any("https://github.com" in " ".join(argv) for argv in argvs)
    assert any(
        argv[:3] == ["git", "clone", "--no-checkout"]
        and argv[3].startswith("/tmp/ws-restore-")
        for argv in argvs
    )
    assert any("checkout" in argv and argv[-1] == "abc123456789" for argv in argvs)
    restored = sandbox_provider.files.get(new_name, {})
    assert restored["/workspace/repo/main.py"] == b"print(1)"


async def test_shared_bundle_is_kept_until_last_snapshot_purged(
    client: TestClient, sandbox_provider: FakeSandboxProvider, tmp_path
) -> None:
    for scope_key in ("conversation:share-a", "conversation:share-b"):
        sandbox = _ensure(client, scope_key)["sandbox"]
        _add_file(
            sandbox_provider,
            sandbox["name"],
            "/workspace/repo/snake.html",
            b"<html></html>",
        )
    _install_git_fake(sandbox_provider, bundle_bytes=b"SHARED-BUNDLE")

    first = _checkpoint(client, "conversation:share-a").json()
    second = _checkpoint(client, "conversation:share-b").json()
    key_a = first["repos"][0]["bundle_key"]
    key_b = second["repos"][0]["bundle_key"]
    assert key_a == key_b
    files = _object_files(tmp_path)
    assert len([path for path in files if path.suffix == ".bundle"]) == 1
    assert len([path for path in files if path.name.endswith(".tar.gz")]) == 2

    await _age_snapshot(client, "conversation:share-a", days=40)
    assert await _purge_expired(client, retention_days=30) == 1
    files = _object_files(tmp_path)
    # A 的归档删掉,但共享 bundle 仍被 B 引用必须保留
    assert len(files) == 2
    assert len([path for path in files if path.suffix == ".bundle"]) == 1
    assert (
        client.get(
            "/v1/workspace-snapshots",
            params={"scope_key": "conversation:share-b"},
            headers=ACCOUNT,
        ).status_code
        == 200
    )

    await _age_snapshot(client, "conversation:share-b", days=40)
    assert await _purge_expired(client, retention_days=30) == 1
    assert _object_files(tmp_path) == []


async def test_shared_bundle_is_kept_when_another_snapshot_is_replaced(
    client: TestClient, sandbox_provider: FakeSandboxProvider, tmp_path
) -> None:
    for scope_key in ("conversation:replace-a", "conversation:replace-b"):
        sandbox = _ensure(client, scope_key)["sandbox"]
        _add_file(
            sandbox_provider,
            sandbox["name"],
            "/workspace/repo/snake.html",
            b"<html></html>",
        )
    _install_git_fake(sandbox_provider, bundle_bytes=b"OLD-BUNDLE")
    _checkpoint(client, "conversation:replace-a")
    second = _checkpoint(client, "conversation:replace-b").json()
    old_bundle_key = second["repos"][0]["bundle_key"]

    # A 换了本地提交重新 checkpoint:旧 bundle 仍被 B 引用,不能被替换流程删掉
    _install_git_fake(
        sandbox_provider,
        head="1111222233334444",
        bundle_bytes=b"NEW-BUNDLE",
    )
    replaced = _checkpoint(client, "conversation:replace-a").json()
    new_bundle_key = replaced["repos"][0]["bundle_key"]
    assert new_bundle_key != old_bundle_key
    files = _object_files(tmp_path)
    assert len([path for path in files if path.suffix == ".bundle"]) == 2
    assert len([path for path in files if path.name.endswith(".tar.gz")]) == 2
    assert (
        client.get(
            "/v1/workspace-snapshots",
            params={"scope_key": "conversation:replace-b"},
            headers=ACCOUNT,
        ).status_code
        == 200
    )


async def test_git_overlay_bundle_too_large_warns_and_skips(
    client: TestClient, sandbox_provider: FakeSandboxProvider, monkeypatch
) -> None:
    sandbox = _ensure(client, "conversation:git-big")["sandbox"]
    name = sandbox["name"]
    _add_file(sandbox_provider, name, "/workspace/repo/snake.html", b"<html>v1</html>")
    _install_git_fake(sandbox_provider, bundle_bytes=b"TOO-LARGE-BUNDLE")
    monkeypatch.setattr(client.app.state.settings, "snapshot_bundle_max_bytes", 4)

    response = _checkpoint(client, "conversation:git-big")
    assert response.status_code == 200, response.text
    meta = response.json()
    assert "bundle_key" not in meta["repos"][0]
    assert any(
        warning.startswith("git_bundle_too_large:/workspace/repo")
        for warning in meta["warnings"]
    )
    assert any(
        warning.startswith("local_commits_not_restorable:/workspace/repo:ahead=1")
        for warning in meta["warnings"]
    )


async def test_checkpoint_git_overlay_stores_only_dirty_files(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    from common.errors import NotFoundError

    sandbox = _ensure(client, "conversation:git")["sandbox"]
    name = sandbox["name"]
    _add_file(sandbox_provider, name, "/workspace/repo/snake.html", b"<html>v1</html>")
    _add_file(sandbox_provider, name, "/workspace/repo/clean.txt", b"clean")
    _add_file(sandbox_provider, name, "/workspace/notes.txt", b"loose")

    async def fake_exec(
        sandbox_name: str,
        argv: list[str],
        *,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        timeout_seconds: int | None = None,
    ):
        from workspace_service.services.sandbox_provider import ExecResult

        del sandbox_name, cwd, env, stdin, timeout_seconds
        if argv[0] == "find":
            return ExecResult(0, "/workspace/repo/.git\n", "", 1, False)
        if argv[0] == "git" and "--get" in argv:
            return ExecResult(
                0, "https://user:token@github.com/o/r.git\n", "", 1, False
            )
        if argv[0] == "git" and "rev-parse" in argv and "HEAD" in argv:
            if "--abbrev-ref" in argv:
                return ExecResult(0, "main\n", "", 1, False)
            return ExecResult(0, "abc123\n", "", 1, False)
        if argv[0] == "git" and "diff" in argv:
            return ExecResult(0, "snake.html\0", "", 1, False)
        if argv[0] == "git" and "ls-files" in argv:
            return ExecResult(0, "", "", 1, False)
        if argv[0] == "git" and "rev-list" in argv:
            return ExecResult(0, "0\n", "", 1, False)
        return ExecResult(0, "", "", 1, False)

    sandbox_provider.exec = fake_exec  # type: ignore[method-assign]
    # 修复 exec 内部读取文件时的 NotFoundError 语义(这里确保文件存在)
    assert "/workspace/repo/snake.html" in sandbox_provider.files[name]
    _ = NotFoundError  # 保持导入在类型检查里被使用

    response = _checkpoint(client, "conversation:git", run_id="r-git")
    assert response.status_code == 200, response.text
    meta = response.json()
    assert meta["mode"] == "git_overlay"
    assert meta["repos"][0]["root"] == "/workspace/repo"
    assert meta["repos"][0]["remote"] == "https://github.com/o/r.git"
    assert meta["repos"][0]["commit"] == "abc123"
    assert meta["repos"][0]["changed"] == ["snake.html"]
    manifest_paths = {item["path"] for item in meta["manifest"]}
    assert manifest_paths == {"/workspace/repo/snake.html", "/workspace/notes.txt"}
    assert "/workspace/repo/clean.txt" not in manifest_paths

    # 重建新沙箱:git_overlay 恢复(fake exec 让 clone/checkout 成功,再写回 overlay)
    await _expire(client, sandbox["id"])
    rebuilt = _ensure(client, "conversation:git")
    assert rebuilt["created"] is True
    restored = sandbox_provider.files.get(rebuilt["sandbox"]["name"], {})
    assert restored["/workspace/repo/snake.html"] == b"<html>v1</html>"
    assert restored["/workspace/notes.txt"] == b"loose"
