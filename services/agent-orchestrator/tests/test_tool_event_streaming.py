"""工具事件增量落库:完成即写、进度按时间节流。

回归背景(线上 2026-12-10):放行后 36 秒事件流零帧,然后 11 条
``run.tool.called.v1`` 在 50ms 内一起冒出来——因为事件只在
``graph.ainvoke`` 返回后由 ``_apply_graph_result`` 统一写。这里锁住新口径:
节点在**每个工具完成的一刻**上报,sink 逐条落库并提交。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from agent_orchestrator.core.config import Settings
from agent_orchestrator.graph.nodes import make_execute_node, make_tool_exec_node
from agent_orchestrator.graph.ports import GraphPorts
from agent_orchestrator.graph.reasoning import ReasoningProjector
from agent_orchestrator.graph.runtime import GRAPH_RUNTIME_KEY, GraphRuntime
from agent_orchestrator.graph.state import RunGraphState
from agent_orchestrator.graph.tool_events import ToolEventProjector
from agent_orchestrator.models.runs import Run, RunEvent
from agent_orchestrator.services.llm import LLMReply, ToolCall
from agent_orchestrator.services.run_tool_events import (
    PROGRESS_EVENT,
    THINKING_EVENT,
    _RunThinkingSink,
    _RunToolEventSink,
)
from database.base import Base
from database.session import create_session_factory, session_scope
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import FakeLLM, _settings

ACCOUNT = "t-1"


def _state(**overrides: Any) -> RunGraphState:
    state: dict[str, Any] = {
        "run_id": "run-1",
        "account_id": ACCOUNT,
        "title": "整理日程",
        "goal": "读目录后写文件",
        "acceptance_criteria": ["产出 snake.html"],
    }
    state.update(overrides)
    return state  # type: ignore[return-value]


class _RecordingSink:
    """最小 ToolEventSink:记录节点上报顺序。"""

    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []
        self.progress_events: list[dict[str, Any]] = []

    async def record(self, record: dict[str, Any]) -> None:  # type: ignore[override]
        self.records.append(dict(record))

    async def progress(self, progress: dict[str, Any]) -> None:  # type: ignore[override]
        self.progress_events.append(dict(progress))


class _TwoToolKit:
    """read → write 两个工具:在第二次执行前快照"已上报几条",证明是增量。"""

    def __init__(self, sink: _RecordingSink) -> None:
        self.sink = sink
        self.seen: list[tuple[str, int]] = []

    def __len__(self) -> int:
        return 2

    def has_dangerous(self) -> bool:
        return False

    def risk(self, name: str) -> str:
        return "write" if name == "write" else "read"

    def kind(self, name: str) -> str:
        return "function"

    def validate_call(self, name: str, arguments: str) -> list[str]:
        return []

    def schemas(self) -> list[dict[str, Any]]:
        return [{"name": "read"}, {"name": "write"}]

    def extended(self, extras: Any) -> _TwoToolKit:
        return self

    def restricted(self, allowed: list[str] | None) -> _TwoToolKit:
        return self

    def with_interaction(self) -> _TwoToolKit:
        return self

    async def execute(
        self,
        name: str,
        arguments: str,
        *,
        tool_call_id: str | None = None,
        approved: bool = True,
        idempotency_key: str | None = None,
    ) -> str:
        self.seen.append((name, len(self.sink.records)))
        return json.dumps({"ok": True, "detail": f"{name} 完成"}, ensure_ascii=False)


async def test_execute_node_reports_each_tool_as_it_completes() -> None:
    """第二个工具执行时,第一个工具的审计行已经上报(不是等节点结束)。"""
    sink = _RecordingSink()
    toolkit = _TwoToolKit(sink)
    fake = FakeLLM(
        [
            LLMReply(
                content="",
                tool_calls=(
                    ToolCall(id="c1", name="read", arguments='{"path":"a"}'),
                    ToolCall(id="c2", name="write", arguments='{"path":"b"}'),
                ),
            ),
            "已完成",
        ]
    )
    runtime = GraphRuntime(
        ports=GraphPorts(),
        tools=ToolEventProjector(sink),  # type: ignore[arg-type]
    )
    node = make_execute_node(fake, lambda account: toolkit)

    update = await node(_state(), {"configurable": {GRAPH_RUNTIME_KEY: runtime}})

    # 增量证据:第二个工具开跑时,第一条审计行已经在 sink 里
    assert toolkit.seen == [("read", 0), ("write", 1)]
    assert [record["name"] for record in sink.records] == ["read", "write"]
    # 执行中进度:每个工具各一条 running(前端"正在执行 X")
    running = [item for item in sink.progress_events if item["phase"] == "running"]
    assert [item["name"] for item in running] == ["read", "write"]
    # 节点返回值不变:工具调用记录仍然完整回传 state
    assert len(update["tool_calls"]) == 2


async def test_tool_exec_node_reports_confirmed_writes_incrementally() -> None:
    """人工确认后的写操作(tool_exec)同样完成即上报。"""
    sink = _RecordingSink()
    toolkit = _TwoToolKit(sink)
    runtime = GraphRuntime(
        ports=GraphPorts(),
        tools=ToolEventProjector(sink),  # type: ignore[arg-type]
    )
    node = make_tool_exec_node(lambda account: toolkit)

    await node(
        _state(
            pending_writes=[
                {"id": "c1", "name": "write", "arguments": '{"path":"snake.html"}'}
            ]
        ),
        {"configurable": {GRAPH_RUNTIME_KEY: runtime}},
    )

    assert [record["name"] for record in sink.records] == ["write"]
    assert [item["phase"] for item in sink.progress_events] == ["running"]


@pytest.fixture
async def factory(tmp_path: Path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """临时 sqlite 文件库 + 建表;用例结束 dispose,避免句柄残留。"""
    settings = _settings(tmp_path, "tool-events.db")
    session_factory = create_session_factory(settings.database_url)
    try:
        async with session_factory.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        yield session_factory
    finally:
        await session_factory.engine.dispose()


def _settings_with_interval(tmp_path: Path, interval: float) -> Settings:
    return _settings(
        tmp_path, "tool-events.db", run_tool_progress_min_interval_seconds=interval
    )


async def _seed_run(factory: async_sessionmaker[AsyncSession]) -> str:
    async with session_scope(factory) as session:
        run = Run(
            account_id=ACCOUNT,
            title="整理日程",
            goal="读写文件",
            status="running",
        )
        session.add(run)
        await session.flush()
        return run.id


async def _events_of(
    factory: async_sessionmaker[AsyncSession], run_id: str
) -> list[RunEvent]:
    async with session_scope(factory) as session:
        rows = await session.scalars(
            select(RunEvent).where(RunEvent.run_id == run_id).order_by(RunEvent.seq)
        )
        return list(rows)


async def test_tool_event_sink_writes_record_immediately(
    factory: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    """record 一次 = 一条 run.tool.called.v1 立即落库(独立事务可见)。"""
    run_id = await _seed_run(factory)
    settings = _settings_with_interval(tmp_path, 0.4)
    async with session_scope(factory) as session:
        run = await session.get(Run, run_id)
        assert run is not None
        sink = _RunToolEventSink(session, run, settings)
        await sink.record(
            {
                "name": "write",
                "arguments": '{"path":"snake.html"}',
                "ok": True,
                "detail": "写入完成",
                "risk": "write",
                "decision": "auto",
                "duration_ms": 12,
            }
        )

    # 新会话读:说明 sink 自己提交了,不等图调用边界
    events = await _events_of(factory, run_id)
    assert [event.type for event in events] == ["run.tool.called.v1"]
    assert events[0].payload["name"] == "write"


async def test_tool_progress_is_throttled_by_time(
    factory: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    """同 (name, phase) 的进度帧在窗口内只写一次;间隔为 0 时逐条写。"""
    run_id = await _seed_run(factory)

    async with session_scope(factory) as session:
        run = await session.get(Run, run_id)
        assert run is not None
        sink = _RunToolEventSink(session, run, _settings_with_interval(tmp_path, 0.4))
        for _ in range(3):
            await sink.progress({"name": "write", "phase": "running"})
    events = await _events_of(factory, run_id)
    assert [event.type for event in events] == [PROGRESS_EVENT]

    async with session_scope(factory) as session:
        run = await session.get(Run, run_id)
        assert run is not None
        sink = _RunToolEventSink(session, run, _settings_with_interval(tmp_path, 0.0))
        for chars in (600, 1200):
            await sink.progress(
                {"name": "write", "phase": "generating", "chars": chars}
            )
    events = await _events_of(factory, run_id)
    assert [event.type for event in events] == [
        PROGRESS_EVENT,
        PROGRESS_EVENT,
        PROGRESS_EVENT,
    ]
    assert [event.payload.get("chars") for event in events[1:]] == [600, 1200]


class _ThinkingSink:
    """最小 ReasoningSink:记录状态帧。"""

    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []

    async def emit(self, frame: dict[str, Any]) -> None:  # type: ignore[override]
        self.frames.append(dict(frame))


async def test_reasoning_projector_reuses_status_frames() -> None:
    """默认档位只发一次开始/结束;同一轮的重复 reasoning 不重复发帧。"""
    sink = _ThinkingSink()
    projector = ReasoningProjector(sink, mode="status")  # type: ignore[arg-type]
    await projector.feed("先算")
    await projector.feed("括号")
    await projector.idle()
    await projector.idle()
    assert sink.frames == [
        {"kind": "status", "active": True},
        {"kind": "status", "active": False},
    ]


async def test_reasoning_projector_raw_is_opt_in() -> None:
    """raw 档位原样下发原文,不发状态帧。"""
    sink = _ThinkingSink()
    projector = ReasoningProjector(sink, mode="raw")  # type: ignore[arg-type]
    await projector.feed("先算")
    await projector.idle()
    assert sink.frames == [{"kind": "raw", "text": "先算"}]


async def test_execute_node_reports_thinking_status() -> None:
    """execute 的模型流里有 reasoning 时,状态帧按开始/结束上报,不落原文。"""
    sink = _ThinkingSink()
    fake = FakeLLM(["答案是 5。"], reasoning={1: ["先算", "括号"]})
    runtime = GraphRuntime(
        ports=GraphPorts(),
        reasoning=ReasoningProjector(sink, mode="status"),  # type: ignore[arg-type]
    )
    node = make_execute_node(fake)

    await node(_state(), {"configurable": {GRAPH_RUNTIME_KEY: runtime}})

    assert sink.frames == [
        {"kind": "status", "active": True},
        {"kind": "status", "active": False},
    ]


async def test_thinking_sink_writes_run_event_immediately(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    """思考状态帧立即写成 run.thinking.v1,不等图调用边界。"""
    run_id = await _seed_run(factory)
    async with session_scope(factory) as session:
        run = await session.get(Run, run_id)
        assert run is not None
        sink = _RunThinkingSink(session, run)
        await sink.emit({"kind": "status", "active": True})

    events = await _events_of(factory, run_id)
    assert [event.type for event in events] == [THINKING_EVENT]
    assert events[0].payload == {"kind": "status", "active": True}
