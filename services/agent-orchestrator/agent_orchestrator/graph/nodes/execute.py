"""execute 节点:LLM 执行 + function-calling 循环 + 危险操作挂起(设计 §6.1/§6.2)。

自 graph/nodes.py 拆出,行为与上限常量不变。
"""

from __future__ import annotations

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
    KIND_INTERACTION,
    ApprovalDecision,
    LLMPort,
    OffloadPort,
    ToolExtrasFactory,
    ToolkitFactory,
    ToolReplyPort,
)
from agent_orchestrator.graph.reply_clean import strip_tool_markup
from agent_orchestrator.graph.runtime import runtime_from_config
from agent_orchestrator.graph.state import RunGraphState
from agent_orchestrator.services.tool_runtime import (
    ConfirmationMode,
    HookBase,
    PlanAction,
    ToolCallJudge,
    execute_tool_call,
)

# execute 内 function-calling 轮次上限(读→查→写→自检→收束)。
# 5 轮太紧:真实的"写文件"任务常在 read/list_dir/write/exec 自检之间就耗尽,
# 剩下的轮次不够,模型只能把成品塞进正文;提到 12 只是放宽上限,
# 模型提前收敛时循环照常 break,不多花 token。
MAX_TOOL_ROUNDS = 12
MAX_CONFIRM_CYCLES = 3  # 写操作人工确认轮次上限(防确认循环)
#: 连续无进展(只读/todo)时的纠正次数上限;耗尽后交 verify 判失败
MAX_PROGRESS_NUDGES = 2
_PROGRESS_TOOLS = frozenset({"write", "edit", "exec", "run_code", "job_start"})


def _schema_name(schema: Any) -> str:
    if not isinstance(schema, dict):
        return ""
    if "name" in schema:
        return str(schema.get("name") or "")
    fn = schema.get("function")
    return str(fn.get("name") or "") if isinstance(fn, dict) else ""


def _progress_record(record: Any) -> bool:
    """工具成功且产生工作区修改(todo_write/只读工具不算进展)。"""
    if not isinstance(record, dict):
        return False
    if record.get("paths"):
        return bool(record.get("ok", True))
    name = str(record.get("name") or "")
    if name in _PROGRESS_TOOLS:
        return bool(record.get("ok", True))
    return False


def _required_deliverables(state: Any) -> list[dict[str, Any]]:
    return [
        item
        for item in (state.get("expected_deliverables") or [])
        if isinstance(item, dict) and bool(item.get("required", True))
    ]


def _nudge_message(expected: list[dict[str, Any]]) -> str:
    lines = ["上一轮只更新了待办或只做了只读操作,没有修改工作区。"]
    lines.append(
        "不要继续调用 todo_write；请立即调用 write 写出以下文件(或用 exec 生成):"
    )
    for item in expected:
        marker = "必选" if item.get("required", True) else "可选"
        filename = item.get("filename") or "(未命名)"
        kind = item.get("kind") or "file"
        description = item.get("description") or ""
        lines.append(f"- {filename} | {kind} | {marker} | {description}")
    lines.append("无法完成时也要先在下一轮用工具产出文件,而不是只在结尾提问。")
    return "\n".join(lines)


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
        required_deliverables = _required_deliverables(state)
        can_progress = any(_schema_name(item) in _PROGRESS_TOOLS for item in schemas)
        mutation_records = 0
        nudges = 0
        disable_todo_next = False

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
        hook_snapshot = state.get("hooks") or []
        hook_base = HookBase(
            account_id=str(state.get("account_id") or ""),
            conversation_id=state.get("conversation_id"),
            run_id=state.get("run_id"),
        )
        judge = ToolCallJudge(
            hooks=runtime.ports.hooks, approval=runtime.ports.approval
        )

        def _capture_todos(name: str, text: str) -> None:
            """todo 快照按 offload 前的原始结果解析(与旧顺序一致)。"""
            nonlocal latest_todos
            update = _todos_update(name, text)
            if update is not None:
                latest_todos = update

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
            round_tools = [
                item
                for item in schemas
                if not (disable_todo_next and _schema_name(item) == "todo_write")
            ]
            disable_todo_next = False
            round_record_start = len(records)
            reply, final_streamed = await _tool_reply(
                llm,
                messages,
                tools=round_tools,
                phase=delta.PHASE_EXECUTE,
                runtime=runtime,
            )
            if not reply.tool_calls:
                if (
                    can_progress
                    and required_deliverables
                    and mutation_records == 0
                    and nudges < MAX_PROGRESS_NUDGES
                ):
                    messages.append(
                        {
                            "role": "user",
                            "content": _nudge_message(required_deliverables),
                        }
                    )
                    nudges += 1
                    disable_todo_next = True
                    continue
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
                # 判定(PreHook → 策略 → 风险档位)与执行(offload/审计/PostHook)
                # 都走共享内核;任务图在这里只把"确认"计划收进 pending_writes。
                plan = await judge.judge(
                    name=call.name,
                    arguments=call.arguments,
                    risk=risk,
                    policies=policies,
                    hooks=hook_snapshot,
                    hook_base=hook_base,
                    confirmation=ConfirmationMode.GATE,
                    confirm_exhausted=state.get("confirm_cycles", 0)
                    >= MAX_CONFIRM_CYCLES,
                )
                if plan.action is PlanAction.REFUSE:
                    # 策略禁用/hook 拒绝/确认次数耗尽:不执行,如实回喂模型
                    output = plan.output or _tool_error("工具调用未执行")
                    record = _record(
                        call.name,
                        call.arguments,
                        output,
                        tool_call_id=getattr(call, "id", None),
                        risk=risk,
                        decision=plan.decision,
                    )
                    await keep_record(record)
                    _tool_item_denied(
                        runtime, call.name, call.arguments, record, node="execute"
                    )
                    messages.append(_tool_message(call.id, output))
                    continue
                if plan.action is PlanAction.CONFIRM:
                    pending.append(
                        {"id": call.id, "name": call.name, "arguments": call.arguments}
                    )
                    continue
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
                # S1:写操作的幂等键跨 attempt 稳定(不含会重新生成的 call id),
                # 崩溃恢复后同一次副作用只发生一次。
                idempotency_key = tool_idempotency_key(
                    run_id=state.get("run_id"),
                    node="execute",
                    tool_name=call.name,
                    arguments=call.arguments,
                    risk=risk,
                )

                async def _recorded(
                    value: Any,
                    *,
                    _name: str = call.name,
                    _arguments: str = call.arguments,
                    _kind: str = item_kind,
                    _span: items.ItemSpan | None = item_span,
                ) -> None:
                    # 先逐条上报(前端工具卡完成即出现),再收口过程项
                    await keep_record(value.record)
                    _tool_item_finish(
                        runtime, _kind, _name, _arguments, _span, value.record
                    )

                def _on_output(text: str, *, _name: str = call.name) -> None:
                    _capture_todos(_name, text)

                try:
                    outcome = await execute_tool_call(
                        toolkit=toolkit,
                        name=call.name,
                        arguments=call.arguments,
                        tool_call_id=getattr(call, "id", None),
                        risk=risk,
                        decision=plan.decision,
                        approved=plan.approved,
                        idempotency_key=idempotency_key,
                        # S6:工具执行期间同样轮询取消;tool-service 侧收到取消
                        # 标记后会放弃等待(services/run_cancel.py 的通知)
                        guard=lambda start: guarded(runtime, start),
                        offloader=offloader,
                        hooks=runtime.ports.hooks,
                        hook_snapshot=hook_snapshot,
                        hook_base=hook_base,
                        # 过程项在 PostHook 之前收口:hook note 只进模型可见内容
                        on_recorded=_recorded,
                        # todo 快照按 offload 前的原始结果解析(与旧顺序一致)
                        on_output=_on_output,
                    )
                except RunCancelled:
                    # 取消不是工具失败:过程项不标 failed,收尾交给图的调用边界
                    raise
                except Exception as exc:
                    _tool_item_fail(runtime, item_span, call.name, call.arguments, exc)
                    raise
                ack = pending_spawn_ack(outcome.output)
                if ack is not None:
                    pending_subagents.append(ack)
                messages.append(_tool_message(call.id, outcome.output))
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
            round_progress = any(
                _progress_record(record) for record in records[round_record_start:]
            )
            if round_progress:
                mutation_records += 1
            elif (
                can_progress
                and required_deliverables
                and not pending_subagents
                and nudges < MAX_PROGRESS_NUDGES
            ):
                messages.append(
                    {"role": "user", "content": _nudge_message(required_deliverables)}
                )
                nudges += 1
                disable_todo_next = True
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
