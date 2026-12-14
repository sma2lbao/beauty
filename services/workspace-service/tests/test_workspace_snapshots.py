"""会话工作区快照:archive/git_overlay checkpoint、重建后自动恢复与隔离。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from database.session import session_scope
from fastapi.testclient import TestClient
from workspace_service.models.sandbox import SandboxInstance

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
