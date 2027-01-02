"""工作区变更 diff、prepare/collect、执行防空转、确定性验收与交付物回收。"""

from __future__ import annotations

import asyncio
import io
import zipfile
from dataclasses import replace
from typing import Any

from agent_orchestrator.graph.deliver_nodes import make_verify_node
from agent_orchestrator.graph.nodes import make_execute_node
from agent_orchestrator.graph.nodes.workspace import (
    make_collect_node,
    make_prepare_node,
)
from agent_orchestrator.graph.ports import GraphPorts
from agent_orchestrator.graph.runtime import GRAPH_RUNTIME_KEY, GraphRuntime
from agent_orchestrator.graph.workspace_changes import (
    diff_manifests,
    match_expected_deliverables,
    validate_file_content,
)
from agent_orchestrator.models.runs import Run
from agent_orchestrator.services import reply_artifacts, sandbox_artifacts
from agent_orchestrator.services.llm import LLMReply, ToolCall
from agent_orchestrator.services.run_artifacts import (
    _capture_workspace_changes,
    _deliver_artifacts,
)
from database.session import create_session_factory, session_scope
from fastapi.testclient import TestClient

from tests.conftest import ACCOUNT, FakeLLM, _create_run

SNAKE_HTML = "<!DOCTYPE html><html><body><script>1</script></body></html>"


class FakeWorkspacePort:
    def __init__(
        self,
        entries: list[dict[str, Any]] | None = None,
        files: dict[str, bytes] | None = None,
    ) -> None:
        self.entries = entries or []
        self.files = files or {}
        self.manifest_calls: list[tuple[str, str]] = []
        self.read_calls: list[tuple[str, str, str]] = []
        self.repo_calls: list[tuple[str, str, dict[str, Any], str | None]] = []
        self.available = True

    async def manifest(
        self, account_id: str, scope_key: str
    ) -> tuple[list[dict[str, Any]], bool] | None:
        self.manifest_calls.append((account_id, scope_key))
        if not self.available:
            return None
        return list(self.entries), False

    async def read_bytes(
        self, account_id: str, scope_key: str, path: str
    ) -> bytes | None:
        self.read_calls.append((account_id, scope_key, path))
        return self.files.get(path)

    async def ensure_repo(
        self,
        account_id: str,
        scope_key: str,
        repo_ref: dict[str, Any],
        workspace_id: str | None,
    ) -> dict[str, Any] | None:
        self.repo_calls.append((account_id, scope_key, repo_ref, workspace_id))
        return {"resolved_commit": "a" * 40, "status": "ready"}


def _runtime(port: Any) -> dict[str, Any]:
    ports = replace(GraphPorts(), workspace=port)
    return {
        "configurable": {
            GRAPH_RUNTIME_KEY: GraphRuntime(ports=ports),
        }
    }


def _state(**overrides: Any) -> dict[str, Any]:
    state: dict[str, Any] = {
        "run_id": "run-1",
        "account_id": "t-1",
        "conversation_id": "c-1",
        "title": "贪吃蛇",
        "goal": "帮我写一个贪吃蛇小游戏",
        "acceptance_criteria": [],
        "expected_deliverables": [
            {
                "filename": "snake.html",
                "kind": "html",
                "description": "贪吃蛇游戏",
                "required": True,
            }
        ],
    }
    state.update(overrides)
    return state


class _Toolkit:
    def __init__(self, names: tuple[str, ...]) -> None:
        self.names = names
        self.executed: list[str] = []

    def __len__(self) -> int:
        return len(self.names)

    @property
    def has_dangerous(self) -> bool:
        return False

    def extended(self, extras: Any) -> _Toolkit:
        return self

    def restricted(self, allowed: list[str]) -> _Toolkit:
        return self

    def with_interaction(self) -> _Toolkit:
        return self

    def risk(self, name: str) -> str:
        return "write"

    def kind(self, name: str) -> str:
        return "function"

    def validate_call(self, name: str, arguments: str) -> list[str]:
        return []

    def schemas(self) -> list[dict[str, Any]]:
        return [{"name": name} for name in self.names]

    async def execute(
        self,
        name: str,
        arguments: str,
        *,
        tool_call_id: str | None = None,
        approved: bool = False,
        idempotency_key: str | None = None,
    ) -> str:
        self.executed.append(name)
        if name == "write":
            return (
                '{"ok": true, "path": "snake.html", "paths": ["/workspace/snake.html"]}'
            )
        return '{"ok": true, "todos": []}'


def test_diff_manifests_reports_added_modified_deleted_and_filters() -> None:
    baseline = [
        {"path": "/workspace/snake.html", "kind": "file", "size_bytes": 10},
        {"path": "/workspace/readme.txt", "kind": "file", "size_bytes": 5},
        {"path": "/workspace/old.py", "kind": "file", "size_bytes": 1},
        {"path": "/workspace/node_modules/x.js", "kind": "file", "size_bytes": 1},
    ]
    current = [
        {"path": "/workspace/snake.html", "kind": "file", "size_bytes": 20},
        {"path": "/workspace/readme.txt", "kind": "file", "size_bytes": 5},
        {"path": "/workspace/new.css", "kind": "file", "size_bytes": 3},
        {"path": "/workspace/node_modules/x.js", "kind": "file", "size_bytes": 2},
    ]
    changes = diff_manifests(
        baseline,
        current,
        expected_deliverables=[{"filename": "old.py", "kind": "code"}],
    )
    by_path = {item["path"]: item for item in changes}
    assert by_path["/workspace/snake.html"]["change"] == "modified"
    assert by_path["/workspace/new.css"]["change"] == "added"
    assert by_path["/workspace/old.py"]["change"] == "deleted"
    assert "/workspace/readme.txt" not in by_path
    assert "/workspace/node_modules/x.js" not in by_path
    satisfied, missing = match_expected_deliverables(
        [{"filename": "snake.html", "required": True}], changes
    )
    assert len(satisfied) == 1 and missing == []


def _zip_bytes(parts: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in parts.items():
            archive.writestr(name, text)
    return buffer.getvalue()


def test_validate_file_content() -> None:
    assert validate_file_content("a.html", "text/html", SNAKE_HTML.encode()) == []
    assert validate_file_content("a.html", "text/html", b"<html><body>") != []
    assert validate_file_content("a.png", "image/png", b"not png") != []
    assert validate_file_content("a.md", "text/markdown", b"# ok") == []
    docx = _zip_bytes({"word/document.xml": "<doc/>"})
    xlsx = _zip_bytes({"xl/workbook.xml": "<workbook/>"})
    pptx = _zip_bytes({"ppt/presentation.xml": "<presentation/>"})
    assert validate_file_content("a.docx", None, docx) == []
    assert validate_file_content("a.xlsx", None, xlsx) == []
    assert validate_file_content("a.pptx", None, pptx) == []
    assert validate_file_content("a.docx", None, b"not zip") != []
    assert validate_file_content("a.xlsx", None, _zip_bytes({"x.xml": "<x/>"})) != []


async def test_prepare_and_collect_nodes_use_workspace_port() -> None:
    port = FakeWorkspacePort(
        entries=[{"path": "/workspace/existing.html", "kind": "file", "size_bytes": 1}]
    )
    config = _runtime(port)
    state = _state()
    prepared = await make_prepare_node()(state, config)
    assert prepared["workspace_snapshot_available"] is True
    assert port.manifest_calls == [("t-1", "conversation:c-1")]
    assert len(prepared["workspace_baseline"]) == 1

    state.update(prepared)
    port.entries = [
        *port.entries,
        {"path": "/workspace/snake.html", "kind": "file", "size_bytes": 42},
    ]
    collected = await make_collect_node()(state, config)
    assert [item["path"] for item in collected["workspace_changes"]] == [
        "/workspace/snake.html"
    ]
    assert collected["workspace_changes"][0]["expected"] is True


async def test_workspace_nodes_noop_when_port_absent() -> None:
    config = {"configurable": {GRAPH_RUNTIME_KEY: GraphRuntime(ports=GraphPorts())}}
    prepared = await make_prepare_node()(_state(), config)
    assert prepared["workspace_snapshot_available"] is False
    assert await make_collect_node()(prepared, config) == {}


async def test_execute_guard_nudges_todo_only_loop() -> None:
    toolkit = _Toolkit(("todo_write", "write"))
    fake = FakeLLM(
        [
            LLMReply(
                content="",
                tool_calls=(
                    ToolCall(
                        id="c1",
                        name="todo_write",
                        arguments='{"todos": []}',
                    ),
                ),
            ),
            LLMReply(
                content="",
                tool_calls=(
                    ToolCall(
                        id="c2",
                        name="write",
                        arguments='{"path": "snake.html", "content": "<html>"}',
                    ),
                ),
            ),
            "已写出 snake.html",
        ]
    )
    node = make_execute_node(fake, lambda account: toolkit)
    update = await node(_state(), _runtime(None))

    assert toolkit.executed == ["todo_write", "write"]
    assert len(fake.calls) == 3
    assert any(
        message.get("role") == "user" and "上一轮" in str(message.get("content"))
        for message in update["tool_history"]
    )
    second_tools = fake.tools_seen[1] or []
    assert all("todo_write" not in str(tool) for tool in second_tools)
    assert any("write" in str(tool) for tool in second_tools)
    assert update["results"] == ["已写出 snake.html"]
    assert len(update["tool_calls"]) == 2


async def test_execute_guard_skipped_without_progress_tools() -> None:
    toolkit = _Toolkit(("todo_write",))
    fake = FakeLLM(
        [
            LLMReply(
                content="",
                tool_calls=(
                    ToolCall(
                        id="c1",
                        name="todo_write",
                        arguments='{"todos": []}',
                    ),
                ),
            ),
            "完成",
        ]
    )
    node = make_execute_node(fake, lambda account: toolkit)
    update = await node(_state(), _runtime(None))
    assert toolkit.executed == ["todo_write"]
    assert update["results"] == ["完成"]


async def test_verify_missing_required_deliverable_fails() -> None:
    port = FakeWorkspacePort()
    fake = FakeLLM(['{"summary": "ok", "verdicts": {"有验收": true}}'])
    state = _state(
        acceptance_criteria=["有验收"],
        workspace_changes=[],
        workspace_snapshot_available=True,
    )
    update = await make_verify_node(fake)(state, _runtime(port))
    assert update["verification_passed"] is False
    assert any("snake.html" in item for item in update["verify_feedback"])
    assert update["verification"]["checks"][0]["passed"] is False


async def test_verify_validates_html_content() -> None:
    changes = [
        {
            "path": "/workspace/snake.html",
            "filename": "snake.html",
            "change": "added",
            "kind": "html",
            "content_type": "text/html",
            "size_bytes": len(SNAKE_HTML),
            "expected": True,
        }
    ]
    port = FakeWorkspacePort(files={"/workspace/snake.html": SNAKE_HTML.encode()})
    fake = FakeLLM(
        [
            '{"summary": "ok", "verdicts": {"有验收": true}}',
            '{"summary": "ok", "verdicts": {"有验收": true}}',
        ]
    )
    state = _state(
        acceptance_criteria=["有验收"],
        workspace_changes=changes,
        workspace_snapshot_available=True,
        workspace_baseline=[],
    )
    update = await make_verify_node(fake)(state, _runtime(port))
    assert update["verification_passed"] is True

    port.files["/workspace/snake.html"] = b"<html><body>broken"
    broken = await make_verify_node(fake)({**state}, _runtime(port))
    assert broken["verification_passed"] is False
    assert any(
        check["name"] == "file:snake.html"
        for check in broken["verification"]["checks"]
        if not check["passed"]
    )


def test_reply_artifact_extracts_single_complete_html() -> None:
    reply = f"```html\n{SNAKE_HTML}\n```\n打开即可游玩"
    artifact = reply_artifacts.extract_reply_artifact(
        reply,
        expected_deliverables=[{"filename": "snake.html", "kind": "html"}],
    )
    assert artifact is not None
    assert artifact.filename == "snake.html"
    assert artifact.kind == "html"
    assert (
        reply_artifacts.extract_reply_artifact(
            "```html\n{SNAKE_HTML}\n```\n```js\nx\n```"
        )
        is None
    )
    assert (
        reply_artifacts.extract_reply_artifact("```html\n<div>fragment</div>\n```")
        is None
    )


class _Reader:
    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = files
        self.calls: list[tuple[str, str, str]] = []

    async def read_bytes(
        self, account_id: str, scope_key: str, path: str
    ) -> bytes | None:
        self.calls.append((account_id, scope_key, path))
        return self.files.get(path)


def test_capture_workspace_changes_and_reply_fallback(client: TestClient) -> None:
    run_id = _create_run(client)
    settings = client.app.state.settings
    changes = [
        {
            "path": "/workspace/snake.html",
            "filename": "snake.html",
            "change": "added",
            "kind": "html",
            "content_type": "text/html",
            "size_bytes": len(SNAKE_HTML),
        },
        {
            "path": "/workspace/old.txt",
            "filename": "old.txt",
            "change": "deleted",
            "kind": "file",
            "content_type": "text/plain",
        },
    ]

    async def _run():
        factory = create_session_factory(settings.database_url)
        reader = _Reader({"/workspace/snake.html": SNAKE_HTML.encode()})
        sandbox_artifacts.configure(reader)
        try:
            async with session_scope(factory) as session:
                run = await session.get(Run, run_id)
                assert run is not None
                rows, errors = await _capture_workspace_changes(
                    session, run, changes, None, max_files=10
                )
                assert errors == []
                assert [(row.kind, row.filename, row.source) for row in rows] == [
                    ("html", "snake.html", "sandbox")
                ]
                assert reader.calls[0][2] == "/workspace/snake.html"
            # 回复代码块兜底:changes 为空 → reply 中完整 HTML 提取成 source=reply
            sandbox_artifacts.reset()
            async with session_scope(factory) as session:
                run = await session.get(Run, run_id)
                assert run is not None
                await _deliver_artifacts(
                    session,
                    run,
                    None,
                    records=[],
                    store=None,
                    workspace=None,
                    downloader=None,
                    max_files=10,
                    reply=f"```html\n{SNAKE_HTML}\n```",
                    workspace_changes=[],
                    expected_deliverables=[
                        {"filename": "snake.html", "kind": "html", "required": True}
                    ],
                )
        finally:
            sandbox_artifacts.reset()
            await factory.engine.dispose()

    asyncio.run(_run())
    listed = client.get(f"/api/v1/runs/{run_id}/artifacts", headers=ACCOUNT).json()
    assert {item["source"] for item in listed} == {"sandbox", "reply"}
    reply_item = next(item for item in listed if item["source"] == "reply")
    assert reply_item["filename"] == "snake.html"
    assert reply_item["kind"] == "html"


def test_assistant_tool_message_sanitizes_invalid_json_arguments() -> None:
    from agent_orchestrator.graph.nodes.messages import _assistant_tool_message
    from agent_orchestrator.services.llm import LLMReply, ToolCall

    reply = LLMReply(
        content="",
        tool_calls=(
            ToolCall(id="c1", name="write", arguments='{"content":"x"} extra'),
            ToolCall(id="c2", name="read", arguments='{"path":"a.txt"}'),
        ),
    )
    message = _assistant_tool_message(reply)
    args = [call["function"]["arguments"] for call in message["tool_calls"]]
    assert args == ["{}", '{"path":"a.txt"}']


async def test_prepare_checks_out_repo_before_baseline() -> None:
    port = FakeWorkspacePort()
    repo_ref = {
        "provider": "github",
        "repository": "octo/hello",
        "ref": "main",
        "path": "/workspace",
    }
    state = _state(repo_ref=repo_ref, workspace_id="ws-1")
    prepared = await make_prepare_node()(state, _runtime(port))
    assert port.repo_calls == [("t-1", "conversation:c-1", repo_ref, "ws-1")]
    assert prepared["workspace_snapshot_available"] is True
