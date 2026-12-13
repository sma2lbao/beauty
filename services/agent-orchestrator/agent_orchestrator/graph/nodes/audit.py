"""工具调用审计与过程项上报:一次调用 → 审计记录 + item 相位(设计 §11.1/§4/§5)。

审计记录与 offload 的形状收敛到 ``services.tool_runtime.audit``(四处执行点共用);
本模块保留图侧的过程项相位上报,并重导出旧名以兼容既有调用方与测试。
"""

from __future__ import annotations

from typing import Any

from agent_orchestrator.graph import items
from agent_orchestrator.graph.runtime import GraphRuntime
from agent_orchestrator.services.tool_runtime.audit import (
    DECISION_APPROVED,
    DECISION_AUTO,
    DECISION_DENIED,
    DECISION_HOOK_DENIED,
    DETAIL_CHARS,
    build_record,
    elapsed_ms,
    maybe_offload,
    tool_error,
)

#: 兼容旧导入路径:审计/offload 的真源在 services.tool_runtime.audit,
#: 图节点与测试仍按原名字从这里取。
__all__ = [
    "DECISION_APPROVED",
    "DECISION_AUTO",
    "DECISION_DENIED",
    "DECISION_HOOK_DENIED",
    "DETAIL_CHARS",
    "_elapsed_ms",
    "_maybe_offload",
    "_record",
    "_tool_error",
    "_tool_item_begin",
    "_tool_item_denied",
    "_tool_item_fail",
    "_tool_item_finish",
]

_record = build_record
_elapsed_ms = elapsed_ms
_maybe_offload = maybe_offload
_tool_error = tool_error

# ---------------------------------------------------------------- 过程项(P1-D)


def _tool_item_begin(
    runtime: GraphRuntime, name: str, arguments: str, *, node: str
) -> tuple[str, items.ItemSpan | None]:
    """上报工具项的 ``started`` 相位(§4/§5),返回 (kind, span) 供 finish 续用。

    没有 sink(直跑节点的单测)时 span 为 None,后续 finish/denied 全部 no-op。
    """

    kind = items.classify_tool_kind(name)
    span = runtime.items.begin(
        kind,
        items.tool_item_title(kind, name, arguments),
        node=node,
        data=items.tool_item_data(kind, name, arguments),
    )
    return kind, span


def _tool_item_finish(
    runtime: GraphRuntime,
    kind: str,
    name: str,
    arguments: str,
    span: items.ItemSpan | None,
    record: dict[str, Any],
) -> None:
    """上报 ``completed`` 相位:data 复用节点 _record 产出的审计字段(§4)。"""

    runtime.items.finish(span, data=items.tool_item_data(kind, name, arguments, record))


def _tool_item_denied(
    runtime: GraphRuntime,
    name: str,
    arguments: str,
    record: dict[str, Any],
    *,
    node: str,
) -> None:
    """未执行的调用(策略禁止/确认拒绝/参数非法):只落一条 completed(§5)。

    status=denied,不伪造 started 相位;data 里 decision/ok 如实保留。
    """

    kind = items.classify_tool_kind(name)
    runtime.items.record(
        kind,
        items.tool_item_title(kind, name, arguments),
        status=items.STATUS_DENIED,
        node=node,
        data=items.tool_item_data(kind, name, arguments, record),
    )


def _tool_item_fail(
    runtime: GraphRuntime,
    span: items.ItemSpan | None,
    name: str,
    arguments: str,
    exc: Exception,
) -> None:
    """执行抛异常:把 started 项收成 failed 相位再向上抛(run.failed 由边界补)。"""

    runtime.items.finish(
        span,
        status=items.STATUS_FAILED,
        data={
            "name": name,
            "arguments": arguments,
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
        },
    )


# ---------------------------------------------------------------- 交互提问(§10)
