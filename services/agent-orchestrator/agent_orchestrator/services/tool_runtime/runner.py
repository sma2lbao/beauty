"""单次工具调用执行:执行 → offload → 审计记录 → 过程项回调 → PostHook。

调用方只决定"执行哪条计划"(见 ``decision.ToolCallJudge``);本模块保证四处
执行点(对话循环、图 execute、图 tool_exec、对话确认)的字段与顺序一致:

1. 执行(可包一层取消/超时 guard),异常原样上抛由调用方收尾;
2. 大结果 offload,审计里记信封字段;
3. 产审计记录(唯一形状,见 ``audit.build_record``);
4. ``on_recorded``:图侧用它把过程项收成 completed,必须在 PostHook 之前
   ——hook note 只进模型可见内容,不进审计/过程项;
5. PostHook 只追加 note,不改记录。
"""

from __future__ import annotations

import inspect
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from agent_orchestrator.graph.ports import (
    HOOK_EVENT_POST_TOOL_USE,
    HookPort,
    OffloadPort,
    append_hook_note,
    build_hook_payload,
)
from agent_orchestrator.services.tool_runtime.audit import (
    build_record,
    elapsed_ms,
    maybe_offload,
    tool_error,
)
from agent_orchestrator.services.tool_runtime.decision import HookBase

#: 取消/超时 guard:包住一次执行,由图的 guarded() 提供。
Guard = Callable[[Callable[[], Awaitable[str]]], Awaitable[str]]


@dataclass(frozen=True, slots=True)
class ToolCallOutcome:
    """一次已执行调用的结果:回喂正文 + 审计记录 + 展示字段。"""

    name: str
    arguments: str
    tool_call_id: str | None
    output: str
    record: dict[str, Any]
    duration_ms: int
    risk: str
    decision: str

    @property
    def ok(self) -> bool:
        return bool(self.record.get("ok"))

    @property
    def error_code(self) -> str | None:
        value = self.record.get("error_code")
        return str(value) if value else None


async def execute_tool_call(
    *,
    toolkit: Any | None,
    name: str,
    arguments: str,
    tool_call_id: str | None,
    risk: str,
    decision: str,
    approved: bool,
    idempotency_key: str | None = None,
    guard: Guard | None = None,
    offloader: OffloadPort | None = None,
    hooks: HookPort | None = None,
    hook_snapshot: Sequence[Mapping[str, Any]] | None = None,
    hook_base: HookBase | None = None,
    on_recorded: Callable[[ToolCallOutcome], Awaitable[None] | None] | None = None,
    on_output: Callable[[str], None] | None = None,
    missing_toolkit_output: str = "工具未配置,操作未执行",
) -> ToolCallOutcome:
    """执行一次调用并产出统一审计记录;不落库、不改图状态。

    ``toolkit`` 为空时按"装配缺失"的失败信封处理(仍走记录与 PostHook),
    与图 tool_exec 的既有语义一致;正常路径下调用方必须给非空工具箱。
    """
    started = time.perf_counter()

    async def _invoke() -> str:
        return await toolkit.execute(
            name,
            arguments,
            tool_call_id=tool_call_id,
            approved=approved,
            idempotency_key=idempotency_key,
        )

    if toolkit is None:
        output = tool_error(missing_toolkit_output)
    elif guard is not None:
        output = await guard(_invoke)
    else:
        output = await _invoke()
    if on_output is not None and toolkit is not None:
        # offload 之前:todo 快照等需要原始结果的调用方在这里读
        on_output(output)
    # 装配缺失的错误信封不 offload(无内容可省,且要保持 ok=False)
    if toolkit is not None:
        output, offload_record = await maybe_offload(offloader, name, output)
    else:
        offload_record = None
    duration_ms = elapsed_ms(started)
    record = build_record(
        name,
        arguments,
        output,
        tool_call_id=tool_call_id,
        risk=risk,
        decision=decision,
        duration_ms=duration_ms,
        offload=offload_record,
    )
    outcome = ToolCallOutcome(
        name=name,
        arguments=arguments,
        tool_call_id=tool_call_id,
        output=output,
        record=record,
        duration_ms=duration_ms,
        risk=risk,
        decision=decision,
    )
    if on_recorded is not None:
        # 过程项回调可能是 async(图侧要先 keep_record 再收口 item)
        recorded = on_recorded(outcome)
        if inspect.isawaitable(recorded):
            await recorded
    if hooks is not None:
        base = hook_base or HookBase()
        post = await hooks.run(
            hook_snapshot or [],
            HOOK_EVENT_POST_TOOL_USE,
            build_hook_payload(
                HOOK_EVENT_POST_TOOL_USE,
                account_id=base.account_id,
                conversation_id=base.conversation_id,
                run_id=base.run_id,
                tool=name,
                arguments=arguments,
                result=output,
            ),
        )
        output = append_hook_note(output, post)
        outcome = replace(outcome, output=output)
    return outcome
