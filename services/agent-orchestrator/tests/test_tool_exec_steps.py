"""确认后的写操作一条一个超步:每条写完都 checkpoint,崩溃只重放没执行的。

回归背景:编排器进程内工具(MCP / skill_run 等)不受 tool-service 幂等键保护
(``services.tools.ToolRegistry.execute`` 会丢掉 key)。此前 ``tool_exec`` 一次
执行整批 ``pending_writes``,节点中途崩溃/重跑会把已经产生副作用的前几条再跑
一遍;拆成一条一超步后,恢复点只落在还没执行的那几条上。
"""

from __future__ import annotations

import json
from typing import Any

from agent_orchestrator.graph.builder import route_after_tool_exec
from agent_orchestrator.graph.nodes import make_tool_exec_node
from agent_orchestrator.graph.ports import GraphPorts
from agent_orchestrator.graph.runtime import GRAPH_RUNTIME_KEY, GraphRuntime
from agent_orchestrator.graph.state import RunGraphState


def _state(**overrides: Any) -> RunGraphState:
    state: dict[str, Any] = {
        "run_id": "run-1",
        "account_id": "t-1",
        "title": "发布两篇说明",
        "goal": "把两篇说明发布出去",
        "acceptance_criteria": ["两篇都已发布"],
    }
    state.update(overrides)
    return state  # type: ignore[return-value]


def _config() -> dict[str, Any]:
    return {"configurable": {GRAPH_RUNTIME_KEY: GraphRuntime(ports=GraphPorts())}}


class _RecordingToolkit:
    """编排器内工具(MCP 那类):只记录执行顺序,不认幂等键。"""

    def __init__(self) -> None:
        self.executed: list[str] = []

    def __len__(self) -> int:
        return 1

    @property
    def has_dangerous(self) -> bool:
        return True

    def risk(self, name: str) -> str:
        return "danger"

    def kind(self, name: str) -> str:
        return "function"

    def validate_call(self, name: str, arguments: str) -> list[str]:
        return []

    def schemas(self) -> list[dict[str, Any]]:
        return [{"name": "publish"}]

    def extended(self, extras: Any) -> _RecordingToolkit:
        return self

    def restricted(self, allowed: list[str] | None) -> _RecordingToolkit:
        return self

    def with_interaction(self) -> _RecordingToolkit:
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
        title = str(json.loads(arguments).get("title") or "")
        self.executed.append(title)
        return json.dumps({"ok": True, "published": title}, ensure_ascii=False)


def _pending(title: str, call_id: str) -> dict[str, Any]:
    return {
        "id": call_id,
        "name": "publish",
        "arguments": json.dumps({"title": title}, ensure_ascii=False),
    }


PENDING = [_pending("第一篇", "call-w1"), _pending("第二篇", "call-w2")]


async def test_tool_exec_runs_one_write_per_step() -> None:
    toolkit = _RecordingToolkit()
    node = make_tool_exec_node(lambda account: toolkit)

    first = await node(_state(pending_writes=PENDING, writes_approved=True), _config())

    # 只执行第一条,其余留到下一个超步;每条写的结果都会随 checkpoint 落盘
    assert toolkit.executed == ["第一篇"]
    assert first["pending_writes"] == PENDING[1:]
    assert first["writes_approved"] is True
    assert first["confirm_cycles"] == 0
    assert len(first["tool_calls"]) == 1

    # 模拟崩溃恢复:从第一个超步之后的 checkpoint 继续,只重放第二条
    second = await node({**_state(), **first}, _config())

    assert toolkit.executed == ["第一篇", "第二篇"]
    assert second["pending_writes"] == []
    assert second["writes_approved"] is False
    # 一轮人工确认只记一次,不按写条数累计
    assert second["confirm_cycles"] == 1
    assert len(second["tool_calls"]) == 1


def test_route_after_tool_exec_loops_while_writes_remain() -> None:
    assert (
        route_after_tool_exec(_state(pending_writes=PENDING, writes_approved=True))
        == "tool_exec"
    )
    assert (
        route_after_tool_exec(
            _state(pending_writes=[], pending_subagents=[{"child_run_id": "c-1"}])
        )
        == "subagent_wait"
    )
    assert route_after_tool_exec(_state(pending_writes=[])) == "execute"
