"""execute 节点:LLM 执行 + function-calling 循环 + 危险操作挂起(设计 §6.1/§6.2)。

自 graph/nodes.py 拆出,行为与上限常量不变。
"""

from __future__ import annotations

import time
from typing import Any

from agent_orchestrator.graph import delta, items, tool_events
from agent_orchestrator.graph.cancellation import (
    RunCancelled,
    guarded,
    raise_if_cancelled,
)
from agent_orchestrator.graph.idempotency import tool_idempotency_key
from agent_orchestrator.graph.nodes.ask import (
    MAX_ASK_CYCLES,
    _build_pending_question,
    _tool_kind,
    _validate_call,
)
from agent_orchestrator.graph.nodes.audit import (
    DECISION_AUTO,
    DECISION_DENIED,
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
    _assistant_tool_message,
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
from agent_orchestrator.graph.plan_nodes import _text_reply, _tool_reply
from agent_orchestrator.graph.ports import (
    HOOK_EVENT_POST_TOOL_USE,
    HOOK_EVENT_PRE_TOOL_USE,
    KIND_INTERACTION,
    ApprovalDecision,
    HookDecision,
    LLMPort,
    OffloadPort,
    ToolExtrasFactory,
    ToolkitFactory,
    ToolReplyPort,
    append_hook_note,
    build_hook_payload,
)
from agent_orchestrator.graph.reply_clean import strip_tool_markup
from agent_orchestrator.graph.runtime import runtime_from_config
from agent_orchestrator.graph.state import RunGraphState

# execute 内 function-calling 轮次上限(读→查→写→自检→收束)。
# 5 轮太紧:真实的"写文件"任务常在 read/list_dir/write/exec 自检之间就耗尽,
# 剩下的轮次不够,模型只能把成品塞进正文;提到 12 只是放宽上限,
# 模型提前收敛时循环照常 break,不多花 token。
MAX_TOOL_ROUNDS = 12
MAX_CONFIRM_CYCLES = 3  # 写操作人工确认轮次上限(防确认循环)


def make_execute_node(
    llm: LLMPort | None,
    toolkit_factory: ToolkitFactory | None = None,
    extras_factory: ToolExtrasFactory | None = None,
    *,
    question_timeout_seconds: int = 900,
    offloader: OffloadPort | None = None,
):
    """execute 节点工厂:LLM 执行;有工具时跑 function-calling 循环(§6.1)。

    - llm=None:确定性桩(dev/测试零外部依赖);
    - 无工具:单轮结果小结;
    - 有工具:≤MAX_TOOL_ROUNDS 轮;轮次用尽再补一次不带工具的收束调用。
      只读与受控写工具(READ/WRITE)直接执行
      并回喂;**危险操作(DANGER)一律不执行**,收集进 pending_writes 交确认闸
      中断等人工放行(§6.2)——放行后由 tool_exec 执行并回喂同一消息流。
    """

    async def execute_node(state: RunGraphState, config=None) -> dict:
        runtime = runtime_from_config(config)
        if llm is None:
            return {
                "results": ["目标已拆解(桩)", "子任务已执行(桩)", "结果已汇总(桩)"],
                "rounds": 1,
            }
        base = _execute_messages(state)
        messages = base + list(state.get("tool_history") or [])
        toolkit = await _load_toolkit(
            state.get("account_id", ""), toolkit_factory, extras_factory, runtime
        )
        allowed = state.get("allowed_tools")
        if toolkit is not None and allowed is not None:
            toolkit = toolkit.restricted(allowed)
        if toolkit is not None:
            # 执行图可见 interaction 工具(chat 路径不打开,§10.9)
            with_interaction = getattr(toolkit, "with_interaction", None)
            if callable(with_interaction):
                toolkit = with_interaction()
        if toolkit is None or len(toolkit) == 0:
            text = await _text_reply(
                llm, messages, phase=delta.PHASE_EXECUTE, runtime=runtime
            )
            return {"results": [text], "rounds": 1}

        schemas = toolkit.schemas()
        records: list[dict[str, Any]] = []

        async def keep_record(record: dict[str, Any]) -> None:
            """记录一次工具调用并立即上报:工具卡按完成顺序逐条出现。

            以往事件只在 ``graph.ainvoke`` 返回后由 services 层统一落库,前端
            表现为"长时间空档 → 一堆工具卡同时冒出";这里改成完成即上报,
            真正的写库/提交在 services 层的 sink(可 no-op)里。
            """
            records.append(record)
            await runtime.tools.record(record)

        reply: ToolReplyPort | None = None
        latest_todos: list[dict[str, str]] | None = None
        # L2:本回合入队(未内联等待)的子代理,交给 subagent_wait 节点挂起等待
        pending_subagents: list[dict[str, Any]] = []
        exhausted = True
        #: 最后一轮正文是否已经作为增量上报过(有则不再整段补报,避免重复)
        final_streamed = False
        for _ in range(MAX_TOOL_ROUNDS):
            # S3:每轮开工前问一次取消——模型调用是多秒级阻塞,不在这里问就会
            # 让已取消的 run 多跑完一整轮工具
            await raise_if_cancelled(runtime)
            runtime.ports.usage.check_budget()
            # S6:模型补全可能跑几十秒,执行期也轮询取消探针,已取消就放弃等待。
            # 有增量通道时边流正文边报(工具轮也是),工具参数生成进度一并透传。
            reply, final_streamed = await _tool_reply(
                llm,
                messages,
                tools=schemas,
                phase=delta.PHASE_EXECUTE,
                runtime=runtime,
            )
            if not reply.tool_calls:
                exhausted = False
                break
            messages.append(_assistant_tool_message(reply))
            pending: list[dict[str, Any]] = []
            policies = state.get("approval_policies") or []
            skip_ids: set[str] = set()
            ask_call = None
            ask_reason = ""
            for call in reply.tool_calls or []:
                if _tool_kind(toolkit, call.name) != KIND_INTERACTION:
                    continue
                risk = str(toolkit.risk(call.name))
                if (
                    runtime.ports.approval.decide(
                        policies, call.name, risk, call.arguments
                    )
                    is ApprovalDecision.DENY
                ):
                    # 账号策略禁用提问:走普通工具的"策略禁止"分支回喂
                    continue
                if state.get("ask_cycles", 0) >= MAX_ASK_CYCLES:
                    ask_reason = f"提问次数已达上限({MAX_ASK_CYCLES}),本次未向用户提问"
                    ask_call = call
                    break
                errors = _validate_call(toolkit, call.name, call.arguments)
                if errors:
                    ask_reason = "提问参数不合法:" + ";".join(errors)
                    ask_call = call
                    break
                ask_call = call
                break
            if ask_call is not None and not ask_reason:
                # 命中交互调用:本回合只处理提问,其余调用一律不执行——
                # ask_gate 中断前零副作用,恢复后由模型下一轮基于答案继续。
                question = _build_pending_question(ask_call, question_timeout_seconds)
                for other in reply.tool_calls or []:
                    if other is ask_call:
                        continue
                    output = _tool_error("本轮包含需要用户回答的提问,其余工具未执行")
                    record = _record(
                        other.name,
                        other.arguments,
                        output,
                        tool_call_id=getattr(other, "id", None),
                        risk=str(toolkit.risk(other.name)),
                        decision=DECISION_DENIED,
                    )
                    await keep_record(record)
                    _tool_item_denied(
                        runtime, other.name, other.arguments, record, node="execute"
                    )
                    messages.append(_tool_message(other.id, output))
                record = _record(
                    ask_call.name,
                    ask_call.arguments,
                    _tool_error("已向用户发起提问,等待回答"),
                    tool_call_id=getattr(ask_call, "id", None),
                    risk=str(toolkit.risk(ask_call.name)),
                    decision=DECISION_AUTO,
                )
                await keep_record(record)
                _tool_item_denied(
                    runtime, ask_call.name, ask_call.arguments, record, node="execute"
                )
                return {
                    "tool_history": messages[len(base) :],
                    "pending_question": question,
                    "tool_calls": records,
                    **_todos_state(latest_todos),
                }
            if ask_call is not None:
                # 不能挂起(轮次用尽/参数非法):如实回喂,本轮其余工具照常执行
                output = _tool_error(ask_reason)
                record = _record(
                    ask_call.name,
                    ask_call.arguments,
                    output,
                    tool_call_id=getattr(ask_call, "id", None),
                    risk=str(toolkit.risk(ask_call.name)),
                    decision=DECISION_DENIED,
                )
                await keep_record(record)
                _tool_item_denied(
                    runtime, ask_call.name, ask_call.arguments, record, node="execute"
                )
                messages.append(_tool_message(ask_call.id, output))
                skip_ids.add(str(getattr(ask_call, "id", "")))
            for call in reply.tool_calls:
                if str(getattr(call, "id", "")) in skip_ids:
                    continue
                risk = str(toolkit.risk(call.name))
                # P1-B:PreToolUse 在审批策略**之前**——hook deny 直接短路,
                # 不进入 decide、不产生 pending;hook allow 不能绕过下面的策略
                pre = await runtime.ports.hooks.run(
                    state.get("hooks") or [],
                    HOOK_EVENT_PRE_TOOL_USE,
                    build_hook_payload(
                        HOOK_EVENT_PRE_TOOL_USE,
                        account_id=str(state.get("account_id") or ""),
                        conversation_id=state.get("conversation_id"),
                        run_id=state.get("run_id"),
                        tool=call.name,
                        arguments=call.arguments,
                    ),
                )
                if pre.decision is HookDecision.DENY:
                    output = _tool_error(f"hook denied: {pre.reason}")
                    record = _record(
                        call.name,
                        call.arguments,
                        output,
                        tool_call_id=getattr(call, "id", None),
                        risk=risk,
                        decision=DECISION_HOOK_DENIED,
                    )
                    await keep_record(record)
                    _tool_item_denied(
                        runtime, call.name, call.arguments, record, node="execute"
                    )
                    messages.append(_tool_message(call.id, output))
                    continue
                decision = runtime.ports.approval.decide(
                    policies, call.name, risk, call.arguments
                )
                if decision is ApprovalDecision.DENY:
                    # 策略禁用:不执行,如实回喂模型(它能据此换个做法)
                    output = _tool_error(
                        f"工具 {call.name} 被账号审批策略禁止使用,本次未执行"
                    )
                    record = _record(
                        call.name,
                        call.arguments,
                        output,
                        tool_call_id=getattr(call, "id", None),
                        risk=risk,
                        decision=DECISION_DENIED,
                    )
                    await keep_record(record)
                    _tool_item_denied(
                        runtime, call.name, call.arguments, record, node="execute"
                    )
                    messages.append(_tool_message(call.id, output))
                    continue
                if decision is ApprovalDecision.CONFIRM:
                    if state.get("confirm_cycles", 0) >= MAX_CONFIRM_CYCLES:
                        # 确认次数达上限:不再打断,如实告知模型未执行
                        output = _tool_error("危险操作确认次数已达上限,本次未执行")
                        record = _record(
                            call.name,
                            call.arguments,
                            output,
                            tool_call_id=getattr(call, "id", None),
                            risk=risk,
                            decision=DECISION_DENIED,
                        )
                        await keep_record(record)
                        _tool_item_denied(
                            runtime, call.name, call.arguments, record, node="execute"
                        )
                        messages.append(_tool_message(call.id, output))
                        continue
                    pending.append(
                        {"id": call.id, "name": call.name, "arguments": call.arguments}
                    )
                    continue
                # 策略 auto:审批流程已放行(不等于人工确认),照实执行并透传
                # approved 作为服务端写操作的风险下限凭据。
                item_kind = items.classify_tool_kind(call.name)
                item_span: items.ItemSpan | None = None
                if call.name not in items.REPORTED_BY_SERVICE_TOOLS:
                    # todo_write 的清单快照由 tools.py 落成 kind=todo item、
                    # spawn_subagent 的子代理项由 services.subagents 落成
                    # kind=subagent item,这里不再重复报一条同名工具项
                    # (denied 分支仍如实上报)。
                    item_kind, item_span = _tool_item_begin(
                        runtime, call.name, call.arguments, node="execute"
                    )
                # S3:工具执行前再问一次——写操作一旦开始就让它跑完(边界内不劈半),
                # 但已取消的 run 不该再发起新的副作用
                await raise_if_cancelled(runtime)
                # 执行中进度:长工具(exec/大文件写)期间前端有"正在调用 X"可看
                await runtime.tools.progress(
                    {
                        "name": call.name,
                        "phase": tool_events.PHASE_RUNNING,
                        "tool_call_id": getattr(call, "id", None),
                    }
                )
                started = time.perf_counter()
                # S1:写操作的幂等键跨 attempt 稳定(不含会重新生成的 call id),
                # 崩溃恢复后同一次副作用只发生一次。
                idempotency_key = tool_idempotency_key(
                    run_id=state.get("run_id"),
                    node="execute",
                    tool_name=call.name,
                    arguments=call.arguments,
                    risk=risk,
                )
                try:
                    # S6:工具执行期间同样轮询取消;tool-service 侧收到取消标记
                    # 后会放弃等待(services/run_cancel.py 的通知),两边不必共用连接
                    output = await guarded(
                        runtime,
                        # 绑定默认值:guard 可能在循环推进后才调用 start(B023)
                        lambda call=call, idempotency_key=idempotency_key: (
                            toolkit.execute(
                                call.name,
                                call.arguments,
                                tool_call_id=getattr(call, "id", None),
                                approved=True,
                                idempotency_key=idempotency_key,
                            )
                        ),
                    )
                except RunCancelled:
                    # 取消不是工具失败:过程项不标 failed,收尾交给图的调用边界
                    raise
                except Exception as exc:
                    _tool_item_fail(runtime, item_span, call.name, call.arguments, exc)
                    raise
                update = _todos_update(call.name, output)
                if update is not None:
                    latest_todos = update
                # 大结果 offload:回喂模型的 tool 消息与审计都记信封,
                # result_chars 因此是信封长度(原始长度在 record 里)。
                output, offload_record = await _maybe_offload(
                    offloader, call.name, output
                )
                record = _record(
                    call.name,
                    call.arguments,
                    output,
                    tool_call_id=getattr(call, "id", None),
                    risk=risk,
                    decision=DECISION_AUTO,
                    duration_ms=_elapsed_ms(started),
                    offload=offload_record,
                )
                await keep_record(record)
                _tool_item_finish(
                    runtime, item_kind, call.name, call.arguments, item_span, record
                )
                # P1-B:PostToolUse 在 offload 与 _record 之后——note 只追加到
                # 模型可见内容,审计记录与过程项保持不变
                post = await runtime.ports.hooks.run(
                    state.get("hooks") or [],
                    HOOK_EVENT_POST_TOOL_USE,
                    build_hook_payload(
                        HOOK_EVENT_POST_TOOL_USE,
                        account_id=str(state.get("account_id") or ""),
                        conversation_id=state.get("conversation_id"),
                        run_id=state.get("run_id"),
                        tool=call.name,
                        arguments=call.arguments,
                        result=output,
                    ),
                )
                output = append_hook_note(output, post)
                ack = pending_spawn_ack(output)
                if ack is not None:
                    pending_subagents.append(ack)
                messages.append(_tool_message(call.id, output))
            if pending:
                # 写操作确认优先(见 route_after_execute):本回合先把手上的写操作
                # 问清楚。同回合已入队的子代理回执不能在这里丢——确认闸之后
                # (tool_exec / 拒绝分支)仍会读 pending_subagents 去等待节点。
                update: dict[str, Any] = {
                    "tool_history": messages[len(base) :],
                    "pending_writes": pending,
                    "tool_calls": records,
                    **_todos_state(latest_todos),
                }
                if pending_subagents:
                    update[PENDING_KEY] = pending_subagents
                return update
            if pending_subagents:
                # L2:父 run 挂起等子代理终态,不占 worker(见 docs/contracts/subagents.md)
                return {
                    "tool_history": messages[len(base) :],
                    PENDING_KEY: pending_subagents,
                    "tool_calls": records,
                    **_todos_state(latest_todos),
                }
        if exhausted and records:
            # 轮次用尽仍在要工具:再给一次"不带工具"的收束调用,把已拿到的
            # 工具结果收敛成正文;否则下游只能拿到空正文,误报成"没读到内容"。
            content = strip_tool_markup(
                await _text_reply(
                    llm, messages, phase=delta.PHASE_EXECUTE, runtime=runtime
                )
            )
        else:
            content = strip_tool_markup(reply.content if reply is not None else "")
            if content and not final_streamed:
                # 没有增量通道(或本轮正文未流式)时补报一次最终正文(§6.3),
                # 让"有工具"的 run 在 execute 阶段也有 token.delta.v1。
                # 已经从 _tool_reply 流式上报过的正文不再重复。
                await runtime.delta.emit_text(content, delta.PHASE_EXECUTE)
        text = content or f"(调用工具 {len(records)} 次后模型未给出结论)"
        return {
            "results": [text],
            "rounds": 1,
            "tool_calls": records,
            "tool_history": messages[len(base) :],
            "pending_writes": [],
            **_todos_state(latest_todos),
        }

    return execute_node
