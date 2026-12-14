"""端到端:plan 预期交付物 → 写文件 → collect diff → verify → deliver。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agent_orchestrator.main import create_app
from agent_orchestrator.services.llm import LLMReply, ToolCall
from common.clients.sandbox import (
    SandboxExecResult,
    SandboxInfo,
    SandboxManifest,
    SandboxManifestEntry,
)
from fastapi.testclient import TestClient

from tests.conftest import _IDP, ACCOUNT, FakeLLM, _settings

SNAKE_HTML = (
    "<!DOCTYPE html><html><head><title>贪吃蛇</title></head>"
    "<body><canvas id='c'></canvas><script>1</script></body></html>"
)
PLAN = """# 执行计划:贪吃蛇小游戏

## 步骤
1. 写出 snake.html

## 验收标准
- [ ] 蛇可移动

## 预期交付物
- [必选] snake.html | html | 贪吃蛇小游戏
"""


class FakeSandbox:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.info = SandboxInfo(
            id="sb-1", name="bm-1", status="running", kind="generic"
        )
        self.checkpoints: list[dict[str, Any]] = []

    async def create(self, account_id: str, **kwargs: Any) -> SandboxInfo:
        del account_id, kwargs
        return self.info

    async def ensure(self, account_id: str, **kwargs: Any) -> tuple[SandboxInfo, bool]:
        del account_id, kwargs
        return self.info, False

    async def get(self, account_id: str, sandbox_id: str) -> SandboxInfo:
        del account_id, sandbox_id
        return self.info

    async def exec(
        self,
        account_id: str,
        sandbox_id: str,
        argv: list[str],
        **kwargs: Any,
    ) -> SandboxExecResult:
        del account_id, sandbox_id, argv, kwargs
        return SandboxExecResult(0, "", "", 1, False)

    async def write_file(
        self, account_id: str, sandbox_id: str, path: str, data: bytes
    ) -> None:
        del account_id, sandbox_id
        self.files[path] = data

    async def read_file(self, account_id: str, sandbox_id: str, path: str) -> bytes:
        del account_id, sandbox_id
        return self.files[path]

    async def manifest(
        self,
        account_id: str,
        sandbox_id: str,
        *,
        path: str = "/workspace",
        depth: int = 8,
        max_entries: int = 2000,
    ) -> SandboxManifest:
        del account_id, sandbox_id, path, depth, max_entries
        entries = tuple(
            SandboxManifestEntry(
                path=file_path,
                name=file_path.rsplit("/", 1)[-1],
                kind="file",
                size_bytes=len(data),
                modified=None,
            )
            for file_path, data in sorted(self.files.items())
        )
        return SandboxManifest(path="/workspace", entries=entries, truncated=False)

    async def checkpoint(
        self,
        account_id: str,
        *,
        scope_key: str,
        run_id: str | None = None,
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        self.checkpoints.append(
            {"account_id": account_id, "scope_key": scope_key, "run_id": run_id}
        )
        return {"id": "snap-1"}

    async def touch(self, account_id: str, sandbox_id: str) -> SandboxInfo:
        del account_id, sandbox_id
        return self.info

    async def destroy(self, account_id: str, sandbox_id: str) -> None:
        del account_id, sandbox_id

    async def aclose(self) -> None:
        return None


class _WriteToolkit:
    def __init__(self, sandbox: FakeSandbox) -> None:
        self.sandbox = sandbox
        self.executed: list[str] = []

    def __len__(self) -> int:
        return 1

    @property
    def has_dangerous(self) -> bool:
        return False

    def extended(self, extras: Any) -> _WriteToolkit:
        return self

    def restricted(self, allowed: list[str]) -> _WriteToolkit:
        return self

    def with_interaction(self) -> _WriteToolkit:
        return self

    def risk(self, name: str) -> str:
        return "write"

    def kind(self, name: str) -> str:
        return "function"

    def validate_call(self, name: str, arguments: str) -> list[str]:
        return []

    def schemas(self) -> list[dict[str, Any]]:
        return [{"name": "write"}]

    async def execute(
        self,
        name: str,
        arguments: str,
        *,
        tool_call_id: str | None = None,
        approved: bool = False,
        idempotency_key: str | None = None,
    ) -> str:
        del tool_call_id, approved, idempotency_key
        self.executed.append(name)
        payload = json.loads(arguments)
        path = f"/workspace/{payload['path']}"
        self.sandbox.files[path] = str(payload["content"]).encode()
        return json.dumps(
            {
                "ok": True,
                "path": payload["path"],
                "paths": [path],
            },
            ensure_ascii=False,
        )


def test_snake_deliverable_full_flow(tmp_path: Path) -> None:
    sandbox = FakeSandbox()
    toolkit = _WriteToolkit(sandbox)
    fake = FakeLLM(
        [
            PLAN,
            LLMReply(
                content="",
                tool_calls=(
                    ToolCall(
                        id="call-1",
                        name="write",
                        arguments=json.dumps(
                            {"path": "snake.html", "content": SNAKE_HTML},
                            ensure_ascii=False,
                        ),
                    ),
                ),
            ),
            "已写出 snake.html",
            '{"summary": "通过", "verdicts": {"蛇可移动": true}}',
            "打开 snake.html 即可游玩。",
        ]
    )
    settings = _settings(
        tmp_path,
        "snake.db",
        llm_enabled=True,
        sandbox_enabled=True,
    )
    app = create_app(
        settings,
        llm_client=fake,
        toolkit_factory=lambda account: toolkit,
        token_verifier=_IDP.verifier(),
        sandbox_client=sandbox,  # type: ignore[arg-type]
    )
    with TestClient(app) as client:
        created = client.post(
            "/api/v1/runs",
            json={"title": "贪吃蛇", "goal": "帮我写一个贪吃蛇小游戏"},
            headers=ACCOUNT,
        )
        run_id = created.json()["id"]
        planned = client.post(f"/api/v1/runs/{run_id}/plan", headers=ACCOUNT).json()
        assert planned["status"] == "awaiting_approval"
        approved = client.post(f"/api/v1/runs/{run_id}/approve", headers=ACCOUNT)
        run = approved.json()
        assert run["status"] == "completed", run.get("status_reason")
        assert run["expected_deliverables"][0]["filename"] == "snake.html"
        assert run["verification"]["passed"] is True

        artifacts = client.get(
            f"/api/v1/runs/{run_id}/artifacts", headers=ACCOUNT
        ).json()
        assert [(a["filename"], a["kind"], a["source"]) for a in artifacts] == [
            ("snake.html", "html", "sandbox")
        ]
        download = client.get(
            f"/api/v1/runs/{run_id}/artifacts/{artifacts[0]['id']}/download",
            headers=ACCOUNT,
        )
        assert download.content == SNAKE_HTML.encode()
        assert sandbox.checkpoints, "run 边界应触发工作区 checkpoint"
