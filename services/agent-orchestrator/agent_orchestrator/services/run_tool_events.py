"""工具事件逐条落库:完成的调用立即写事件,进度帧按时间节流。

从 ``services/run_events.py`` 拆出(单文件体量 ratchet,RFC-006 R-45):
``_apply_graph_result`` 过去只在 ``graph.ainvoke`` 返回后一次性补写全部
``run.tool.called.v1``——一个跑 30s 的 execute 节点因此在前端表现为
"一直空档 → 一堆工具卡同时出现"。这里把落库挪到"每个工具完成的一刻",
SSE(1s 轮询)就能按到达顺序逐条推给前端;图边界的补写仍保留,按已落库
条数去重(见 ``_apply_graph_result``),不会重复。

进度帧(参数生成中/执行中)只用于展示,按时间节流后写
``run.tool.progress.v1``,不进 outbox。
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from agent_orchestrator.graph import tool_events
from agent_orchestrator.graph.reasoning import (
    EVENT_TYPE as THINKING_EVENT,
)
from agent_orchestrator.graph.reasoning import ReasoningProjector
from agent_orchestrator.models.runs import Run
from agent_orchestrator.repositories import TOOL_CALLED_EVENT
from agent_orchestrator.services.run_events import (
    _reset_if_invalid,
    append_event,
)
from agent_orchestrator.services.run_execution_tool_events import (
    _tool_event_payload,
)

if TYPE_CHECKING:
    from agent_orchestrator.core.config import Settings

logger = structlog.get_logger(__name__)

#: 工具进度事件类型(展示面,不进 outbox,不触发 run 失效重取)
PROGRESS_EVENT = "run.tool.progress.v1"


class _RunEventSink:
    """展示面事件接收基类:立即落库并提交,失败只 warning。"""

    def __init__(self, session: AsyncSession, run: Run) -> None:
        self._session = session
        self._run = run

    async def _commit(self) -> None:
        try:
            await self._session.commit()
        except Exception as exc:  # noqa: BLE001
            # 展示面事件写失败不该打断执行:节点里的副作用已经发生,
            # 图边界的补写会兜住工具审计;进度帧丢了不影响语义。
            logger.warning("run event flush failed", run_id=self._run.id, exc_info=True)
            await _reset_if_invalid(self._session, exc)


class _RunToolEventSink(_RunEventSink):
    """工具事件接收端:``record`` 写审计行,``progress`` 写展示进度。"""

    def __init__(self, session: AsyncSession, run: Run, settings: Settings) -> None:
        super().__init__(session, run)
        self._min_interval = max(0.0, settings.run_tool_progress_min_interval_seconds)
        #: 每个 (name, phase) 上次写进度事件的时刻
        self._last_progress_at: dict[tuple[str, str], float] = {}

    async def record(self, record: dict[str, Any]) -> None:
        await append_event(
            self._session,
            self._run,
            TOOL_CALLED_EVENT,
            _tool_event_payload(record),
        )
        await self._commit()

    async def progress(self, progress: dict[str, Any]) -> None:
        name = str(progress.get("name") or "")
        phase = str(progress.get("phase") or tool_events.PHASE_RUNNING)
        key = (name, phase)
        now = time.monotonic()
        last = self._last_progress_at.get(key)
        if last is not None and now - last < self._min_interval:
            return
        self._last_progress_at[key] = now
        payload: dict[str, Any] = {"name": name, "phase": phase}
        chars = progress.get("chars")
        if isinstance(chars, int) and chars > 0:
            payload["chars"] = chars
        call_id = progress.get("tool_call_id")
        if call_id:
            payload["tool_call_id"] = str(call_id)
        await append_event(
            self._session,
            self._run,
            PROGRESS_EVENT,
            payload,
            record_outbox=False,
        )
        await self._commit()


class _RunThinkingSink(_RunEventSink):
    """思考状态接收端:``{kind, active}`` 帧写成 ``run.thinking.v1``。"""

    async def emit(self, frame: dict[str, Any]) -> None:
        await append_event(
            self._session,
            self._run,
            THINKING_EVENT,
            dict(frame),
            record_outbox=False,
        )
        await self._commit()


@asynccontextmanager
async def _tool_stream(
    session: AsyncSession, run: Run, settings: Settings
) -> AsyncIterator[tool_events.ToolEventProjector]:
    """图调用边界:构造本次 run 的工具事件投影器(未开启时为空投影器)。"""
    if not settings.run_tool_events_streaming:
        yield tool_events.ToolEventProjector()
        return
    sink = _RunToolEventSink(session, run, settings)
    # 与 _delta_stream 同理:开跑前的写入先落库,避免未提交旧事务挡住 flush。
    await session.commit()
    yield tool_events.ToolEventProjector(sink)


@asynccontextmanager
async def _thinking_stream(
    session: AsyncSession, run: Run, settings: Settings
) -> AsyncIterator[ReasoningProjector]:
    """图调用边界:构造本次 run 的思考状态投影器(off 时为空投影器)。

    与工具事件同一套提交姿势:状态帧立即落库,前端按 SSE 轮询节奏看到
    "正在思考 → 结束";原文仅在 raw 档位下发。
    """
    mode = (settings.reasoning_display or "status").lower()
    if mode == "off":
        yield ReasoningProjector()
        return
    sink = _RunThinkingSink(session, run)
    await session.commit()
    yield ReasoningProjector(sink, mode=mode)
