"""执行图 plan 节点与提示词(自 nodes.py 拆出)。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agent_orchestrator.graph import delta, tool_events
from agent_orchestrator.graph.cancellation import guarded
from agent_orchestrator.graph.plan_parse import (
    merge_acceptance_criteria,
    parse_plan_markdown,
    sanitize_expected_deliverables,
)
from agent_orchestrator.graph.ports import (
    LLMPort,
    ToolCallPort,
    ToolReplyPort,
)
from agent_orchestrator.graph.repo_context import (
    repo_acceptance_criteria,
    repo_block,
)
from agent_orchestrator.graph.runtime import GraphRuntime, runtime_from_config
from agent_orchestrator.graph.state import RunGraphState
from agent_orchestrator.graph.todos import render_todo_block

PLAN_SYSTEM_PROMPT = (
    "你是任务规划助手。依据目标与验收标准产出 Markdown 执行计划:"
    "以「# 执行计划」开头,含「## 步骤」编号列表,每步是一个可执行动作;"
    "末尾「## 验收标准」用「- [ ] 」清单逐条列出;"
    "若任务需要产出文件成品(网页、脚本、文档、图片等),追加「## 预期交付物」段,"
    "每行格式为「- [必选] 文件名 | 类型 | 说明」或「- [可选] ...」,"
    "类型取 html/image/pdf/markdown/document/spreadsheet/presentation/code/file;"
    "不需要文件成品时省略该段。不要输出计划之外的任何文字。"
)


async def _text_reply(
    llm: LLMPort,
    messages: list[dict[str, Any]],
    *,
    phase: str,
    runtime: GraphRuntime,
) -> str:
    """取一段模型正文:有增量/思考通道时边流边报(§6.3 token.delta.v1)。

    节点仍然只上报文本、不碰数据库——落库在 services 层的图调用边界。
    注入实现(测试假客户端等)不一定支持 stream/stream_events,没有就退回
    complete,行为与不流式时完全一致。调用前先过 token 预算闸(P0-3)。
    """
    runtime.ports.usage.check_budget()
    stream_events = getattr(llm, "stream_events", None)
    streaming = runtime.delta.active() or runtime.reasoning.active()
    if streaming and callable(stream_events):
        # 思考状态需要 reasoning 帧,``stream`` 只给正文,因此优先走事件流。
        iterator = stream_events(messages).__aiter__()
        parts: list[str] = []
        while True:
            try:
                event = await guarded(runtime, lambda: anext(iterator))
            except StopAsyncIteration:
                break
            reasoning = getattr(event, "reasoning", "") or ""
            if reasoning:
                await runtime.reasoning.feed(reasoning)
            text = getattr(event, "text", "") or ""
            if text:
                await runtime.reasoning.idle()
                parts.append(text)
                await runtime.delta.emit_text(text, phase)
        await runtime.reasoning.idle()
        return "".join(parts)
    if not runtime.delta.active() or not hasattr(llm, "stream"):
        return (await guarded(runtime, lambda: llm.complete(messages))).content
    # 流式时"等下一段"本身也可能卡住(首 token 前),所以每段都过一次 guard
    iterator = llm.stream(messages).__aiter__()
    parts: list[str] = []
    while True:
        try:
            piece = await guarded(runtime, lambda: anext(iterator))
        except StopAsyncIteration:
            break
        parts.append(piece)
        await runtime.delta.emit_text(piece, phase)
    return "".join(parts)


@dataclass(frozen=True)
class StreamedReply:
    """流式取回的回复:正文 + (可选)工具调用(满足 ToolReplyPort)。"""

    content: str
    tool_calls: tuple[ToolCallPort, ...] = ()


async def _tool_reply(
    llm: LLMPort,
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]],
    phase: str,
    runtime: GraphRuntime,
) -> tuple[ToolReplyPort, bool]:
    """取一轮"可能带工具调用"的回复:正文边流边报,工具调用在收尾片整包返回。

    与 :func:`_text_reply` 的差别是工具轮也要有可见进度:

    - 模型边写正文边发的 ``tool_progress`` 转成工具进度事件(参数生成中);
    - 正文增量随即报给前端,execute 阶段不再是"整段黑屏";
    - 工具调用只在收尾片出现,这里原样收下交给节点执行。

    第二个返回值表示"正文已经作为增量上报过",调用方据此避免整段重复补报。
    注入实现(测试假客户端)没有 ``stream_events`` 时退回 ``complete``。
    """

    runtime.ports.usage.check_budget()
    stream_events = getattr(llm, "stream_events", None)
    if not (runtime.delta.active() or runtime.reasoning.active()) or not callable(
        stream_events
    ):
        reply = await guarded(runtime, lambda: llm.complete(messages, tools=tools))
        return reply, False
    # "等下一段"本身也可能卡住(首 token / 参数生成中),每段都过一次 guard
    iterator = stream_events(messages, tools=tools).__aiter__()
    parts: list[str] = []
    calls: tuple[ToolCallPort, ...] = ()
    streamed = False
    while True:
        try:
            event = await guarded(runtime, lambda: anext(iterator))
        except StopAsyncIteration:
            break
        reasoning = getattr(event, "reasoning", "") or ""
        if reasoning:
            await runtime.reasoning.feed(reasoning)
        progress = getattr(event, "tool_progress", None)
        if progress is not None:
            await runtime.reasoning.idle()
            await runtime.tools.progress(
                {
                    "name": getattr(progress, "name", "") or "",
                    "phase": tool_events.PHASE_GENERATING,
                    "chars": getattr(progress, "chars", 0) or 0,
                    "index": getattr(progress, "index", 0) or 0,
                }
            )
        text = getattr(event, "text", "") or ""
        if text:
            await runtime.reasoning.idle()
            streamed = True
            parts.append(text)
            await runtime.delta.emit_text(text, phase)
        event_calls = getattr(event, "tool_calls", ()) or ()
        if event_calls:
            await runtime.reasoning.idle()
            calls = tuple(event_calls)
    await runtime.reasoning.idle()
    return StreamedReply(content="".join(parts), tool_calls=calls), streamed


def _skill_block(state: RunGraphState) -> str:
    """Skill 约束(系统提示词):plan/execute/verify/deliver 都要遵循。"""
    prompt = state.get("skill_system_prompt")
    if not prompt:
        return ""
    return f"\n\n技能约束(必须遵循):\n{prompt}"


def _memory_block(state: RunGraphState) -> str:
    """长期记忆召回块(§6.7):跨会话沉淀的偏好/事实,四个节点都要参考。

    内容由 services 层在起图时按目标检索拼好(自带小标题),空串=没召回;
    节点是纯函数只读它,召回失败在服务层降级为空,不阻断执行。
    """
    block = state.get("memory_block")
    if not block:
        return ""
    return f"\n\n{block}"


def _agent_block(state: RunGraphState) -> str:
    """子代理角色块(P1-E):子 run 的角色名与角色提示词注入各阶段系统提示。

    顶层 run 没有 ``agent_name``/``agent_prompt``(缺省),返回空串、行为不变;
    子 run 由 services 层按 ``runs.agent_*`` 注入,模型据此扮演指定角色。
    """

    name = state.get("agent_name")
    prompt = state.get("agent_prompt")
    if not name and not prompt:
        return ""
    parts = ["\n\n子代理角色(必须遵循):"]
    if name:
        parts.append(f"名称:{name}")
    if prompt:
        parts.append(prompt)
    return "\n".join(parts)


def _context_block(state: RunGraphState) -> str:
    """上下文工程注入块(P1-F,§7.3):统一 plan/execute/verify/deliver 装配。

    有 context_block(services 层用 ContextPipeline 渲染好的 AGENTS.md /
    技能卡片 / 记忆段)时用它;没有(旧 checkpoint、未装配)时回退改造前的
    「技能约束 + 记忆召回」两段,行为与旧版严格一致。返回值可直接拼进系统
    提示词(自带前置空行),空串=两段都没有。子代理角色块始终最前(P1-E):
    角色约束优先于通用上下文。
    """
    agent = _agent_block(state)
    block = state.get("context_block")
    if block:
        return agent + f"\n\n{block}"
    return agent + _skill_block(state) + _memory_block(state)


def _todo_block(state: RunGraphState) -> str:
    """任务清单块(M4):每轮消息重建时注入最新清单,空清单返回空串。

    替换式而不是累积式:历史 tool 消息里已经有一份清单快照,再往系统提示里
    叠就等于同一份清单占两处上下文;这里始终只用 state 里的最新一份。
    """

    block = render_todo_block(state.get("todos"))
    if not block:
        return ""
    return f"\n\n{block}"


def _criteria_block(criteria: list[str]) -> str:
    return "\n".join(f"- {c}" for c in criteria) or "(无显式验收标准)"


def _instructions_block(state: RunGraphState) -> str:
    """用户追加指令(§6.5):消费后并入各节点提示词,模型必须遵循。"""
    instructions = state.get("extra_instructions") or []
    if not instructions:
        return ""
    lines = "\n".join(f"- {item}" for item in instructions)
    return f"\n\n用户追加指令(必须遵循):\n{lines}"


def _conversation_block(state: RunGraphState) -> str:
    """对话多轮上下文:让模型理解"接着刚才的做"(非首条消息时才有)。"""
    history = state.get("conversation_history") or []
    if not history:
        return ""
    role_labels = {"user": "用户", "assistant": "助手"}
    lines = "\n".join(
        f"{role_labels.get(str(item.get('role')), '用户')}: {item.get('content') or ''}"
        for item in history
    )
    return f"\n\n之前的对话(多轮上下文,理解当前目标用):\n{lines}"


def _stub_plan(state: RunGraphState) -> dict:
    criteria = repo_acceptance_criteria(
        merge_acceptance_criteria(list(state.get("acceptance_criteria") or []), []),
        state,
    )
    checklist = "\n".join(f"- [ ] {c}" for c in criteria) or "- [ ] (无显式验收标准)"
    instructions = state.get("extra_instructions") or []
    extra = ""
    if instructions:
        lines = "\n".join(f"- {item}" for item in instructions)
        extra = f"\n## 用户追加指令\n\n{lines}\n"
    deliverables = sanitize_expected_deliverables(
        state.get("expected_deliverables") or []
    )
    deliverable_block = ""
    if deliverables:
        rows = []
        for item in deliverables:
            marker = "必选" if item.get("required", True) else "可选"
            filename = item.get("filename") or "(未命名)"
            kind = item.get("kind") or "file"
            description = item.get("description") or ""
            rows.append(f"- [{marker}] {filename} | {kind} | {description}")
        deliverable_block = "\n## 预期交付物\n\n" + "\n".join(rows) + "\n"
    plan = f"""# 执行计划:{state["title"]}

## 目标

{state["goal"]}

## 步骤

1. 解析目标,拆解子任务
2. 执行子任务并记录结果
3. 逐项核对验收标准
4. 产出交付物

## 验收标准

{checklist}
{deliverable_block}{extra}"""
    return {
        "plan_markdown": plan,
        "acceptance_criteria": criteria,
        "expected_deliverables": deliverables,
    }


def make_plan_node(llm: LLMPort | None):
    """plan 节点工厂:LLM 生成计划(§6.1 可编辑工件)。

    resume 重试时保留用户已编辑的计划,不覆盖(先判 plan_markdown)。
    """

    async def plan_node(state: RunGraphState, config=None) -> dict:
        # config 由 LangGraph 运行时注入(带本次调用的 GraphRuntime);
        # 直跑节点的单测可只传 state,此时回退默认运行期。
        runtime = runtime_from_config(config)
        if state.get("plan_markdown"):
            # 已有计划(恢复/重试/fork):不覆盖;缺结构化字段时从正文补齐。
            update: dict[str, Any] = {}
            parsed_criteria, parsed_deliverables = parse_plan_markdown(
                str(state.get("plan_markdown") or "")
            )
            if not state.get("acceptance_criteria") and parsed_criteria:
                update["acceptance_criteria"] = parsed_criteria
            if not state.get("expected_deliverables") and parsed_deliverables:
                update["expected_deliverables"] = [
                    item.as_dict() for item in parsed_deliverables
                ]
            return update
        if llm is None:
            return _stub_plan(state)
        criteria = repo_acceptance_criteria(
            merge_acceptance_criteria(list(state.get("acceptance_criteria") or []), []),
            state,
        )
        plan_markdown = await _text_reply(
            llm,
            [
                {
                    "role": "system",
                    "content": PLAN_SYSTEM_PROMPT + _context_block(state),
                },
                {
                    "role": "user",
                    "content": (
                        f"目标:{state.get('goal', '')}\n"
                        f"标题:{state.get('title', '')}\n"
                        f"验收标准:\n{_criteria_block(criteria)}"
                        f"{repo_block(state)}"
                        f"{_conversation_block(state)}"
                        f"{_instructions_block(state)}"
                    ),
                },
            ],
            phase=delta.PHASE_PLAN,
            runtime=runtime,
        )
        parsed_criteria, parsed_deliverables = parse_plan_markdown(plan_markdown)
        criteria = repo_acceptance_criteria(
            merge_acceptance_criteria(criteria, parsed_criteria),
            state,
        )
        return {
            "plan_markdown": plan_markdown,
            "acceptance_criteria": criteria,
            "expected_deliverables": [item.as_dict() for item in parsed_deliverables],
        }

    return plan_node
