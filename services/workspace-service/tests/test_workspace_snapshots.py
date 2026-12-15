"""会话工作区快照:archive checkpoint、清理与工作区删除级联。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import ACCOUNT, OTHER, FakeSandboxProvider
from tests.support.workspace_snapshots import (
    _add_file,
    _age_snapshot,
    _checkpoint,
    _ensure,
    _expire,
    _object_files,
    _purge_expired,
    _purge_orphans,
)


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
