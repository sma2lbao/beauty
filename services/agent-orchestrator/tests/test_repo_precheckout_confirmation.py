"""repo_ref 预检出与确认额度交互的回归测试。"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

from agent_orchestrator.graph.builder import (
    build_run_graph,
    route_after_execute,
    route_after_verify,
)
from agent_orchestrator.graph.deliver_nodes import fail_node, make_verify_node
from agent_orchestrator.graph.nodes import make_execute_node, make_plan_node
from agent_orchestrator.graph.nodes.workspace import make_prepare_node
from agent_orchestrator.graph.ports import GraphPorts
from agent_orchestrator.graph.repo_context import repo_acceptance_criteria
from agent_orchestrator.graph.runtime import GRAPH_RUNTIME_KEY, GraphRuntime
from agent_orchestrator.services.llm import LLMReply, ToolCall
from agent_orchestrator.services.tool_runtime import (
    CONFIRM_EXHAUSTED_PROMPT,
    effective_tool_risk,
    is_readonly_shell_command,
)

from tests.fixtures.llm import FakeLLM

REPO_REF = {
    "provider": "github",
    "repository": "sma2lbao/beauty",
    "ref": "main",
    "path": "/workspace",
}
COMMIT = "7b5ebd7" + "0" * 33


class _WorkspacePort:
    def __init__(self) -> None:
        self.manifest_calls: list[tuple[str, str]] = []
        self.repo_calls: list[tuple[Any, ...]] = []

    async def manifest(
        self, account_id: str, scope_key: str
    ) -> tuple[list[dict[str, Any]], bool] | None:
        self.manifest_calls.append((account_id, scope_key))
        return [], False

    async def read_bytes(
        self, account_id: str, scope_key: str, path: str
    ) -> bytes | None:
        return None

    async def ensure_repo(
        self,
        account_id: str,
        scope_key: str,
        repo_ref: dict[str, Any],
        workspace_id: str | None,
    ) -> dict[str, Any] | None:
        self.repo_calls.append((account_id, scope_key, repo_ref, workspace_id))
        return {
            "provider": "github",
            "repository": "sma2lbao/beauty",
            "path": "/workspace",
            "branch": "main",
            "requested_ref": "main",
            "resolved_commit": COMMIT,
            "status": "ready",
        }


def _runtime(port: Any | None = None) -> dict[str, Any]:
    ports = GraphPorts() if port is None else replace(GraphPorts(), workspace=port)
    return {"configurable": {GRAPH_RUNTIME_KEY: GraphRuntime(ports=ports)}}


def _repo_state(**overrides: Any) -> dict[str, Any]:
    state: dict[str, Any] = {
        "run_id": "run-1",
        "account_id": "t-1",
        "conversation_id": "c-1",
        "title": "clone beauty",
        "goal": "帮我clone beauty 项目到 工作区中",
        "repo_ref": dict(REPO_REF),
        "repo_checkout": {
            "provider": "github",
            "repository": "sma2lbao/beauty",
            "path": "/workspace",
            "branch": "main",
            "resolved_commit": COMMIT,
            "status": "ready",
        },
        "acceptance_criteria": [],
    }
    state.update(overrides)
    return state


async def test_prepare_records_repo_checkout_and_plan_targets_workspace_root() -> None:
    """预检出到 /workspace 根:plan 注入状态并改写子目录验收为标准仓库验收。"""
    port = _WorkspacePort()
    state = _repo_state(acceptance_criteria=["工作区中存在名为 beauty 的目录"])
    prepared = await make_prepare_node()(state, _runtime(port))
    assert port.repo_calls == [("t-1", "conversation:c-1", REPO_REF, None)]
    assert prepared["repo_checkout"]["path"] == "/workspace"
    assert prepared["repo_checkout"]["branch"] == "main"
    assert prepared["repo_checkout"]["resolved_commit"] == COMMIT

    state.update(prepared)
    fake = FakeLLM(
        [
            "# 执行计划\n\n## 步骤\n1. 检查仓库\n\n"
            "## 验收标准\n- [ ] 工作区中存在名为 beauty 的目录\n"
            f"- [ ] {COMMIT[:7]} 已检出\n"
        ]
    )
    planned = await make_plan_node(fake)(state, _runtime())
    prompt = "\n".join(str(m.get("content") or "") for m in fake.calls[0])
    assert "仓库预检出状态(必须遵循)" in prompt
    assert "检出路径:/workspace" in prompt
    assert "当前分支:main" in prompt
    assert f"检出 commit:{COMMIT}" in prompt
    assert "验收对象是 /workspace 本身" in prompt
    assert "不要要求存在名为 beauty 的子目录" in prompt

    criteria = planned["acceptance_criteria"]
    assert not any("名为 beauty 的目录" in item for item in criteria)
    assert any(
        "工作区 /workspace 本身是有效 Git 仓库" in item
        and "当前分支为 main" in item
        and COMMIT in item
        for item in criteria
    )


async def test_verify_uses_root_checkout_criteria_and_context() -> None:
    """verify 用 /workspace 根仓库验收,不再拿 /workspace/beauty 子目录判定。"""
    state = _repo_state(acceptance_criteria=["工作区中存在名为 beauty 的目录"])
    expected_criteria = repo_acceptance_criteria(state["acceptance_criteria"], state)
    assert len(expected_criteria) == 1
    canonical = expected_criteria[0]
    fake = FakeLLM(
        [
            json.dumps(
                {"summary": "仓库已就绪", "verdicts": {canonical: True}},
                ensure_ascii=False,
            )
        ]
    )
    result = await make_verify_node(fake)(state, _runtime())
    prompt = "\n".join(str(m.get("content") or "") for m in fake.calls[0])
    assert "仓库预检出状态(必须遵循)" in prompt
    assert "验收对象是 /workspace 本身" in prompt
    assert "名为 beauty 的目录" not in prompt
    assert canonical in prompt
    assert result["verification_passed"] is True


def test_route_and_fail_stop_rework_when_confirmation_exhausted() -> None:
    assert route_after_execute({"confirm_exhausted": True}) == "fail"
    assert (
        route_after_verify(
            {"verification_passed": False, "rounds": 0, "confirm_exhausted": True}
        )
        == "fail"
    )
    failed = fail_node({"confirm_exhausted": True})
    assert failed["final_status"] == "failed"
    assert failed["status_reason"] == CONFIRM_EXHAUSTED_PROMPT
    assert "重新授权" in failed["status_reason"]
    assert "新建任务" in failed["status_reason"]


class _ExecToolkit:
    def __init__(self) -> None:
        self.executed: list[str] = []

    def __len__(self) -> int:
        return 1

    @property
    def has_dangerous(self) -> bool:
        return True

    def risk(self, name: str) -> str:
        return "danger" if name == "exec" else "read"

    def kind(self, name: str) -> str:
        return "function"

    def validate_call(self, name: str, arguments: str) -> list[str]:
        return []

    def schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {"name": "exec", "parameters": {"type": "object"}},
            }
        ]

    def extended(self, extras: Any) -> _ExecToolkit:
        return self

    def restricted(self, allowed: list[str] | None) -> _ExecToolkit:
        return self

    def with_interaction(self) -> _ExecToolkit:
        return self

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
        command = str(json.loads(arguments).get("command") or "")
        self.executed.append(command)
        return json.dumps({"exit_code": 0, "stdout": "ok", "stderr": ""})


def _exec_call(command: str, call_id: str = "call-1") -> LLMReply:
    return LLMReply(
        content="",
        tool_calls=(
            ToolCall(
                id=call_id,
                name="exec",
                arguments=json.dumps({"command": command}),
            ),
        ),
    )


def test_readonly_shell_classifier_is_conservative() -> None:
    for command in (
        "pwd",
        "ls -la /workspace",
        "pwd && ls",
        "git status",
        "git -C /workspace status",
        "git remote -v",
        "git ls-remote origin",
        "git fetch origin main",
        "git log --oneline -5 | head -20",
        "git config --get remote.origin.url",
    ):
        assert is_readonly_shell_command(command), command
    for command in (
        "git clone https://github.com/sma2lbao/beauty /workspace/beauty",
        "git clone https://github.com/sma2lbao/beauty beauty",
        "echo hi > /workspace/a.txt",
        "rm -rf /workspace/beauty",
        "find /workspace -name '*.py' -delete",
        "git branch -D foo",
        "git config user.name x",
        "cat a; rm -rf /workspace",
        "ls $(rm x)",
        "ls\ngit clone x y",
    ):
        assert not is_readonly_shell_command(command), command
    assert (
        effective_tool_risk("exec", json.dumps({"command": "git status"}), "danger")
        == "read"
    )
    assert (
        effective_tool_risk(
            "exec",
            json.dumps({"command": "git clone https://x/y /workspace/beauty"}),
            "danger",
        )
        == "danger"
    )


async def test_readonly_exec_runs_without_confirmation_when_quota_exhausted() -> None:
    "只读 exec 在确认额度耗尽后仍按 read/auto 执行,不产生 pending_writes。"
    toolkit = _ExecToolkit()
    fake = FakeLLM([_exec_call("git status"), "已完成排查"])
    state = {
        "run_id": "run-1",
        "account_id": "t-1",
        "title": "排查",
        "goal": "看看仓库状态",
        "confirm_cycles": 3,
        "tool_history": [],
    }
    result = await make_execute_node(fake, lambda account: toolkit)(state, _runtime())
    assert toolkit.executed == ["git status"]
    assert result.get("pending_writes") == []
    assert not result.get("confirm_exhausted")
    record = result["tool_calls"][0]
    assert record["risk"] == "read"
    assert record["decision"] == "auto"


async def test_write_exec_exhaustion_stops_immediately_with_prompt() -> None:
    """写命令在确认额度耗尽时拒绝执行、标记 confirm_exhausted 并提示重新授权。"""
    toolkit = _ExecToolkit()
    fake = FakeLLM([_exec_call("git clone https://x/y /workspace/beauty")])
    state = {
        "run_id": "run-1",
        "account_id": "t-1",
        "title": "clone",
        "goal": "clone beauty",
        "confirm_cycles": 3,
        "tool_history": [],
    }
    result = await make_execute_node(fake, lambda account: toolkit)(state, _runtime())
    assert toolkit.executed == []
    assert result.get("pending_writes") == []
    assert result.get("confirm_exhausted") is True
    assert result["results"] == [CONFIRM_EXHAUSTED_PROMPT]
    assert "确认次数已达上限" in result["tool_calls"][0]["detail"]


async def test_max_confirm_cycles_is_configurable() -> None:
    toolkit = _ExecToolkit()
    # 上限改为 1:confirm_cycles=1 即耗尽
    fake = FakeLLM([_exec_call("git clone https://x/y /workspace/beauty")])
    state = {
        "run_id": "run-1",
        "account_id": "t-1",
        "title": "clone",
        "goal": "clone beauty",
        "confirm_cycles": 1,
        "tool_history": [],
    }
    result = await make_execute_node(
        fake, lambda account: toolkit, max_confirm_cycles=1
    )(state, _runtime())
    assert result.get("confirm_exhausted") is True
    assert toolkit.executed == []
    # 上限为 2 时同一次调用仍进入确认闸
    toolkit2 = _ExecToolkit()
    fake2 = FakeLLM([_exec_call("git clone https://x/y /workspace/beauty")])
    result2 = await make_execute_node(
        fake2, lambda account: toolkit2, max_confirm_cycles=2
    )(state, _runtime())
    assert not result2.get("confirm_exhausted")
    assert result2["pending_writes"][0]["name"] == "exec"


def test_build_run_graph_accepts_max_confirm_cycles(monkeypatch: Any) -> None:
    seen: list[Any] = []
    import agent_orchestrator.graph.builder as builder

    real = builder.make_execute_node

    def spy(*args: Any, **kwargs: Any):
        seen.append(kwargs.get("max_confirm_cycles"))
        return real(*args, **kwargs)

    monkeypatch.setattr(builder, "make_execute_node", spy)
    build_run_graph(max_confirm_cycles=7)
    assert seen == [7]
