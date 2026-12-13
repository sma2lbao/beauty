"""工具调用审计记录与 offload 并入(四处执行点共用的唯一字段形状)。

对话循环、图 execute、图 tool_exec、对话确认端点原先各自拼一份记录;字段一旦
分叉,前端与审计就会看到不同的 ok/error_code/decision。这里只做纯函数与协议,
不碰数据库、不碰图状态。
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from typing import Any

from agent_orchestrator.graph.ports import OffloadPort
from agent_orchestrator.graph.tool_results import (
    is_tool_error,
    parse_tool_error,
    tool_result_fields,
)

#: 审计记录 decision 值域:策略自动放行 / 人工确认后放行 / 未执行(拒绝)/
#: 被应用级 hook 拒绝(design/hooks.md §6.2)。
DECISION_AUTO = "auto"
DECISION_APPROVED = "approved"
DECISION_DENIED = "denied"
DECISION_HOOK_DENIED = "hook_denied"

#: detail 里保留的结果原文长度(与 P0 一致,前端旧字段语义不变)。
DETAIL_CHARS = 200


def elapsed_ms(started: float) -> int:
    """perf_counter 起点 -> 毫秒整数(审计不关心微秒)。"""

    return int((time.perf_counter() - started) * 1000)


def tool_error(message: str) -> str:
    """拒绝/未执行的回喂信封(与工具错误同形,模型能据此换做法)。"""

    return json.dumps({"error": message}, ensure_ascii=False)


def build_record(
    name: str,
    arguments: str,
    output: str,
    *,
    tool_call_id: str | None = None,
    risk: str = "danger",
    decision: str = DECISION_AUTO,
    duration_ms: int = 0,
    offload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """一次工具调用的审计记录(设计 §11.1)。

    P0 字段 name/arguments/ok/detail 语义不变;P1 扩充:

    - tool_call_id:模型的调用 id(tool-service 幂等键,缺省空串);
    - risk:read/write/danger;decision:auto/approved/denied/hook_denied;
    - error_code:从结果信封解析(parse_tool_error),成功为 None;
    - duration_ms:调用方用 perf_counter 计时;result_chars 是原始结果长度;
    - truncated/paths/sha256_before|after:来自成功信封(§7.2/§7.3),
      没有就缺省(False/[]/None),事件 payload 侧再按 16KB 上限裁剪;
    - offload:OffloadPort 的决策记录(offloaded/offload_path/original_chars),
      非空时原样并入(长结果被换成引用信封后,result_chars 是信封长度)。
    """

    fields = tool_result_fields(output)
    record: dict[str, Any] = {
        "name": name,
        "arguments": arguments,
        "ok": not is_tool_error(output),
        "detail": output[:DETAIL_CHARS],
        "tool_call_id": tool_call_id or "",
        "risk": risk,
        "decision": decision,
        "error_code": parse_tool_error(output),
        "duration_ms": duration_ms,
        "result_chars": len(output),
        "truncated": fields.get("truncated", False),
        "paths": fields.get("paths", []),
        "sha256_before": fields.get("sha256_before"),
        "sha256_after": fields.get("sha256_after"),
    }
    if offload:
        # offload 决策自带审计字段;这里只负责并入,不解释其语义。
        record.update(dict(offload))
    return record


async def maybe_offload(
    offloader: OffloadPort | None,
    tool_name: str,
    output: str,
) -> tuple[str, Mapping[str, Any] | None]:
    """按注入的 offload 口决定是否把大结果换成引用信封(§6.6)。

    未注入 offloader 时原样返回(与改造前完全一致);落盘、配额与失败降级
    都由 OffloadPort 实现负责,这里不感知沙箱细节。
    """

    if offloader is None:
        return output, None
    decision = await offloader.maybe_offload(tool_name, output)
    return decision.content, decision.record
