"""任务执行的工具事件通道:节点上报、services 层逐条落库。

与 ``graph/delta.py`` 同构:节点是纯函数,只把"工具完成/正在准备"上报给注入
的投影器;真正的事件写入与提交在 services 层的图调用边界完成。

为什么需要它:工具事件过去只在 ``graph.ainvoke`` 返回后由
``_apply_graph_result`` 统一落库,一个跑了 30s 的 execute 节点因此在前端看起来
是"一直空档 → 一堆工具卡同时出现"。这里让每个工具一完成就落一条,前端按
SSE 轮询节奏逐条看到。

未注入 sink(单测直跑节点、无 worker 的场景)时全部 no-op,节点行为与
"不落事件"完全一致。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from agent_orchestrator.graph.ports import ToolEventSink

#: 进度相位:模型正在生成该工具的参数 / 工具正在执行
PHASE_GENERATING = "generating"
PHASE_RUNNING = "running"


@dataclass(frozen=True, slots=True)
class ToolEventProjector:
    """一次图调用的工具事件投影器:显式持有 sink,无 sink 时静默 no-op。"""

    sink: ToolEventSink | None = None

    def active(self) -> bool:
        return self.sink is not None

    async def record(self, record: Mapping[str, Any]) -> None:
        """上报一条已完成的工具调用(审计行)。"""
        if self.sink is not None:
            await self.sink.record(record)

    async def progress(self, progress: Mapping[str, Any]) -> None:
        """上报一条进行中的工具进度(参数生成/执行中),不改变执行语义。"""
        if self.sink is not None:
            await self.sink.progress(progress)
