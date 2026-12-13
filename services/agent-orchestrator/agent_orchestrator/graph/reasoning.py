"""任务执行的思考状态通道:节点上报、services 层落库。

与 ``graph/delta.py`` / ``graph/tool_events.py`` 同构:节点只把模型流里的
reasoning 增量交给注入的投影器,真正的 run 事件写入在 services 层边界完成。

事件形状与对话 SSE 的 thinking 状态帧一致:``{kind:"status", active: bool}``;
默认档位只发开始/结束,原文只在 ``raw`` 档位下发(调试/自托管)。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

#: run 事件类型:思考状态(展示面,不进 outbox)
EVENT_TYPE = "run.thinking.v1"

#: 与 Settings.reasoning_display 同值域。
MODES = frozenset({"off", "status", "summary", "raw"})


class ReasoningSink(Protocol):
    """思考状态接收方(services 层实现):把帧写成 run 事件。"""

    async def emit(self, frame: Mapping[str, Any]) -> None: ...


class ReasoningFrames:
    """把 reasoning 增量按展示档位折成帧(对话与任务共用)。

    - off:丢弃;
    - status/summary:每次"开始思考"只发一帧 ``{kind: status, active: true}``,
      正文/工具开始前补一帧 ``active: false``;summary 目前没有厂商摘要,
      退化为 status(不把原文当摘要);
    - raw:原样下发 ``{kind: raw, text}``。
    """

    def __init__(self, mode: str | None) -> None:
        normalized = (mode or "status").lower()
        self._mode = normalized if normalized in MODES else "status"
        self._active = False

    @property
    def mode(self) -> str:
        return self._mode

    def feed(self, text: str) -> list[dict[str, Any]]:
        """收到一段 reasoning 增量,返回要下发的帧(可能为空)。"""
        if self._mode == "off" or not text:
            return []
        if self._mode == "raw":
            return [{"kind": "raw", "text": text}]
        if self._active:
            return []
        self._active = True
        return [{"kind": "status", "active": True}]

    def idle(self) -> list[dict[str, Any]]:
        """正文/工具开始或本轮结束:补一帧"思考结束"(幂等)。"""
        if self._mode in ("off", "raw") or not self._active:
            return []
        self._active = False
        return [{"kind": "status", "active": False}]


@dataclass(slots=True)
class ReasoningProjector:
    """一次图调用的思考状态投影器:显式持有 sink,无 sink 时静默 no-op。"""

    sink: ReasoningSink | None = None
    mode: str = "status"
    _frames: ReasoningFrames = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._frames = ReasoningFrames(self.mode)

    def active(self) -> bool:
        """本次图调用是否有思考状态接收方。"""
        return self.sink is not None

    async def feed(self, text: str) -> None:
        if self.sink is None:
            return
        for frame in self._frames.feed(text):
            await self.sink.emit(frame)

    async def idle(self) -> None:
        if self.sink is None:
            return
        for frame in self._frames.idle():
            await self.sink.emit(frame)
