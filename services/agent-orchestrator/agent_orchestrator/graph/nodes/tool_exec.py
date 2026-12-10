"""tool_exec 节点:执行已人工确认的危险操作,把结果回喂同一消息流(设计 §6.2)。

自 graph/nodes.py 拆出,行为与审计字段不变。
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from functools import partial
from typing import Any

from agent_orchestrator.graph import items, tool_events
from agent_orchestrator.graph.cancellation import (
    RunCancelled,
    guarded,
    raise_if_cancelled,
)
from agent_orchestrator.graph.idempotency import tool_idempotency_key
from agent_orchestrator.graph.nodes.audit import (
    DECISION_APPROVED,
    DECISION_HOOK_DENIED,
    _elapsed_ms,
    _maybe_offload,
    _record,
    _tool_error,
    _tool_item_begin,
    _tool_item_denied,
    _tool_item_fail,
    _tool_item_finish,
)
from agent_orchestrator.graph.nodes.messages import (
    _execute_messages,
    _todos_state,
    _todos_update,
    _tool_message,
)
from agent_orchestrator.graph.nodes.subagent_wait import (
    PENDING_KEY,
    pending_spawn_ack,
)
from agent_orchestrator.graph.nodes.toolkit import _load_toolkit
from agent_orchestrator.graph.ports import (
    HOOK_EVENT_POST_TOOL_USE,
    HOOK_EVENT_PRE_TOOL_USE,
    RISK_DANGER,
    HookDecision,
    OffloadPort,
    ToolExtrasFactory,
    ToolkitFactory,
    append_hook_note,
    build_hook_payload,
)
from agent_orchestrator.graph.runtime import runtime_from_config
from agent_orchestrator.graph.state import RunGraphState


def make_tool_exec_node(
    toolkit_factory: ToolkitFactory | None,
    extras_factory: ToolExtrasFactory | None = None,
    *,
    offloader: OffloadPort | None = None,
):
    """执行已确认的危险操作:一次超步一条,结果回喂同一消息流(§6.2)。"""

    async def tool_exec_node(state: RunGraphState, config=None) -> dict:
        runtime = runtime_from_config(config)
        pending = list(state.get("pending_writes") or [])
        # 一个超步只执行一条已确认的写:节点输出会被 checkpoint,后面某条写
        # 失败或进程在节点中途崩溃时,恢复点只会重放还没执行的那几条,已经
        # 产生副作用的不再随整个节点重跑(routing 见 builder.route_after_tool_exec)。
        remaining = pending[1:]
        base = _execute_messages(state)
        messages = base + list(state.get("tool_history") or [])
        toolkit = await _load_toolkit(
            state.get("account_id", ""), toolkit_factory, extras_factory, runtime
        )
        allowed = state.get("allowed_tools")
        if toolkit is not None and allowed is not None:
            toolkit = toolkit.restricted(allowed)
        records: list[dict[str, Any]] = []
        latest_todos: list[dict[str, str]] | None = None

        async def keep_record(record: dict[str, Any]) -> None:
            """记录并立即上报:人工确认后的写操作也逐条出现工具卡。"""
            records.append(record)
            await runtime.tools.record(record)

        # L2:同回合 execute 已入队的子代理回执(写确认之前就 spawn 的那批),
        # 确认完成后连同本节点新产生的回执一起交给 subagent_wait 等待。
        pending_subagents = list(state.get(PENDING_KEY) or [])
        for call in pending[:1]:
            name = str(call.get("name") or "")
            arguments = str(call.get("arguments") or "{}")
            call_id = str(call.get("id") or "") or None
            risk = toolkit.risk(name) if toolkit is not None else RISK_DANGER
            # P1-B:人工确认后的重放同样过 PreToolUse;deny 不执行(置信仍留
            # pending 语义由调用方处理,这里只回喂并跳过本轮执行)
            pre = await runtime.ports.hooks.run(
                state.get("hooks") or [],
                HOOK_EVENT_PRE_TOOL_USE,
                build_hook_payload(
                    HOOK_EVENT_PRE_TOOL_USE,
                    account_id=str(state.get("account_id") or ""),
                    conversation_id=state.get("conversation_id"),
                    run_id=state.get("run_id"),
                    tool=name,
                    arguments=arguments,
                ),
            )
            if pre.decision is HookDecision.DENY:
                output = _tool_error(f"hook denied: {pre.reason}")
                record = _record(
                    name,
                    arguments,
                    output,
                    tool_call_id=call_id,
                    risk=str(risk),
                    decision=DECISION_HOOK_DENIED,
                )
                await keep_record(record)
                _tool_item_denied(runtime, name, arguments, record, node="tool_exec")
                messages.append(_tool_message(str(call.get("id") or ""), output))
                continue
            # S3:每次写操作前问一次取消——已取消的 run 不再发起新的副作用,
            # 已开始的这一次让它跑完(边界内不劈半)
            await raise_if_cancelled(runtime)
            # 执行中进度:人工确认后的写操作同样要有"正在调用 X"可看
            await runtime.tools.progress(
                {
                    "name": name,
                    "phase": tool_events.PHASE_RUNNING,
                    "tool_call_id": call_id,
                }
            )
            started = time.perf_counter()
            offload_record: Mapping[str, Any] | None = None
            if toolkit is None:
                # 装配缺失的错误信封不 offload(无内容可省,且要保持 ok=False)。
                output = _tool_error("工具未配置,写操作未执行")
                record = _record(
                    name,
                    arguments,
                    output,
                    tool_call_id=call_id,
                    risk=str(risk),
                    decision=DECISION_APPROVED,
                    duration_ms=_elapsed_ms(started),
                )
                await keep_record(record)
                _tool_item_denied(runtime, name, arguments, record, node="tool_exec")
            else:
                item_kind = items.classify_tool_kind(name)
                item_span: items.ItemSpan | None = None
                if name not in items.REPORTED_BY_SERVICE_TOOLS:
                    # 与 execute 分支同一口径:过程项由 services 层上报的工具
                    # 不在这里重复报同名工具项。
                    item_kind, item_span = _tool_item_begin(
                        runtime, name, arguments, node="tool_exec"
                    )
                idempotency_key = tool_idempotency_key(
                    run_id=state.get("run_id"),
                    node="tool_exec",
                    tool_name=name,
                    arguments=arguments,
                    risk=str(risk),
                )
                try:
                    # 人工确认已放行:approved=True 是服务端写操作的风险凭据。
                    # S6:执行期轮询取消,已取消就放弃等待这次写的结果。
                    # partial 在定义时就绑定循环变量(B023:start 推迟调用)
                    output = await guarded(
                        runtime,
                        partial(
                            toolkit.execute,
                            name,
                            arguments,
                            tool_call_id=call_id,
                            approved=True,
                            idempotency_key=idempotency_key,
                        ),
                    )
                except RunCancelled:
                    # 取消不是工具失败(同 execute 节点):过程项不标 failed
                    raise
                except Exception as exc:
                    _tool_item_fail(runtime, item_span, name, arguments, exc)
                    raise
                update = _todos_update(name, output)
                if update is not None:
                    latest_todos = update
                output, offload_record = await _maybe_offload(offloader, name, output)
                record = _record(
                    name,
                    arguments,
                    output,
                    tool_call_id=call_id,
                    risk=str(risk),
                    decision=DECISION_APPROVED,
                    duration_ms=_elapsed_ms(started),
                    offload=offload_record,
                )
                await keep_record(record)
                _tool_item_finish(
                    runtime, item_kind, name, arguments, item_span, record
                )
            # P1-B:PostToolUse 在 offload/_record 之后,note 只进模型可见内容
            post = await runtime.ports.hooks.run(
                state.get("hooks") or [],
                HOOK_EVENT_POST_TOOL_USE,
                build_hook_payload(
                    HOOK_EVENT_POST_TOOL_USE,
                    account_id=str(state.get("account_id") or ""),
                    conversation_id=state.get("conversation_id"),
                    run_id=state.get("run_id"),
                    tool=name,
                    arguments=arguments,
                    result=output,
                ),
            )
            output = append_hook_note(output, post)
            # 人工确认的写操作本身也可能是 spawn_subagent:回执同样要留到
            # 等待节点,否则父 run 会带着"已入队但不等待"的子代理继续跑。
            ack = pending_spawn_ack(output)
            if ack is not None:
                pending_subagents.append(ack)
            messages.append(_tool_message(str(call.get("id") or ""), output))
        return {
            "tool_history": messages[len(base) :],
            # 还有待执行项:保持放行状态,路由回到本节点再跑下一条;跑完才交回 execute。
            "pending_writes": remaining,
            "writes_approved": bool(remaining),
            "tool_calls": records,
            # 一轮人工确认只记一次,不按写操作条数累计(router 每写一个超步)。
            "confirm_cycles": 0 if remaining else 1,
            PENDING_KEY: pending_subagents,
            **_todos_state(latest_todos),
        }

    return tool_exec_node
