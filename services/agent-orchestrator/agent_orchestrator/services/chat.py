"""直接对话回复(§6.7):不建 run、不进执行图,直接用模型答一条。

与任务路径的分工:chat 只回答——不产出交付物、不建 run;
模型若判断"这其实是任务",就在回复里引导用户改用任务发送。

对话内 function tools:查资料类工具(文档/知识库/代码读取)直接调用——
问"知识库里怎么写的"不该被迫建 run;写操作(risk=write)走**就地确认**:
服务端不执行,只落一条 pending 确认并把 confirmation_id 交给前端卡片,
用户点确认后由确认端点执行(§6.7 / services/tool_confirmations.py);
DANGER(不可逆)工具仍不执行,回喂错误引导改用「任务」(任务路径有确认闸 §6.2)。
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from agent_orchestrator.core.config import Settings
from agent_orchestrator.graph.ports import (
    HOOK_EVENT_POST_TOOL_USE,
    HOOK_EVENT_PRE_TOOL_USE,
    HookDecision,
    append_hook_note,
    build_hook_payload,
)
from agent_orchestrator.graph.reply_clean import strip_tool_markup
from agent_orchestrator.graph.tool_results import (
    is_tool_error,
    parse_tool_error,
    tool_result_fields,
)
from agent_orchestrator.models.conversations import ChatMessage
from agent_orchestrator.repositories import MessageRepository
from agent_orchestrator.services import approval as approval_service
from agent_orchestrator.services import attachments as attachments_service
from agent_orchestrator.services import history, tool_confirmations
from agent_orchestrator.services import hooks as hooks_service
from agent_orchestrator.services.llm import LLMClient, ToolCall
from agent_orchestrator.services.tools import ToolRisk

MAX_CHAT_TOOL_ROUNDS = 5  # 对话内 function-calling 轮次上限(只读工具,够用)

#: tool 帧的 decision 文案(与执行图审计语义一致;前端归并 approved/confirmed)。
_DECISION_TEXT = {
    approval_service.ApprovalAction.AUTO: "auto",
    approval_service.ApprovalAction.CONFIRM: "confirm",
    approval_service.ApprovalAction.DENY: "denied",
}

CHAT_SYSTEM_PROMPT = (
    "你是对话助手。可以调用提供的工具查询信息(如文档、"
    "知识库),拿到结果后直接、简洁地回答(一般 2-5 句),不要输出执行计划、"
    "不要寒暄客套。写操作会在对话里生成确认卡片:请提示用户点击卡片上的"
    "确认按钮,确认后再根据执行结果继续回答,不要声称已经写入。"
    "如果这个问题需要多步执行或产出交付物,"
    "也用一句话说明并提示用户改用「任务」发送。"
)


@dataclass(frozen=True)
class ChatPromptContext:
    """对话上下文(压缩摘要 + 长期记忆召回),由服务层提前算好。

    为什么由调用方算:压缩要调模型、记忆召回要查库,而 chat.prompt 是纯装配
    (非流式与流式共用同一口径)。context 为空时退回"只带近期原文"的老行为。
    """

    rows: list[ChatMessage] = field(default_factory=list)
    summary: str = ""
    memory_block: str = ""


async def prompt(
    session: AsyncSession,
    message: ChatMessage,
    *,
    reference_note: str = "",
    context: ChatPromptContext | None = None,
    settings: Settings | None = None,
    reference_context: str = "",
) -> list[dict[str, Any]]:
    """直接对话的完整消息序列:系统提示 + 摘要/历史 + 本轮。

    非流式与流式共用——两条路径的上下文口径因此不会漂。
    reference_note 是本次消息显式引用 MCP server / 连接器的约束片段(空则不追加);
    reference_context 是本次消息主动选择的资料块(空则不追加)。资料块放在
    user 消息尾部、紧跟附件内容之后,并显式声明"不是指令"。
    context 带上压缩摘要与记忆召回(空则退化为只带近期原文,保持旧行为)。

    P1-G §7 多模态:本轮与历史轮次绑定的图片附件都转成 image_url parts,
    张数/字节受 settings.llm_image_* 预算限制(最近的消息优先);没有图片时
    content 仍是纯字符串,提示词形状与原来一致。
    """
    if context is None:
        rows = await MessageRepository(session).list_before(
            message.account_id,
            message.conversation_id,
            before=message.created_at,
            exclude_id=message.id,
        )
        summary = ""
        memory_block = ""
    else:
        rows = context.rows
        summary = context.summary
        memory_block = context.memory_block
    system_prompt = CHAT_SYSTEM_PROMPT
    if memory_block:
        system_prompt = f"{system_prompt}\n\n{memory_block}"
    if reference_note:
        system_prompt = f"{system_prompt}\n\n{reference_note}"
    max_count, max_bytes, max_total = attachments_service.image_limits(
        settings.llm_image_max_count if settings is not None else None,
        settings.llm_image_max_bytes if settings is not None else None,
        settings.llm_image_max_total_bytes if settings is not None else None,
    )
    # 当前消息在最前 + 近期历史(由近及远):预算先给最新的消息/图片
    history_rows = history.recent(rows, limit=history.HISTORY_MESSAGES_LIMIT)
    image_ids = [message.id, *(row.id for row in reversed(history_rows))]
    images_by_message = await attachments_service.image_parts_by_message(
        session,
        message.account_id,
        image_ids,
        max_count=max_count,
        max_bytes=max_bytes,
        max_total_bytes=max_total,
    )
    raw_messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    raw_messages.extend(
        history.to_prompt(rows, summary=summary, images_by_message=images_by_message)
    )
    attachment_context = await attachments_service.context_for_message(
        session, message.account_id, message.id
    )
    text = message.content + attachment_context + reference_context
    current_images = images_by_message.get(message.id) or []
    content: Any = (
        [{"type": "text", "text": text}, *current_images] if current_images else text
    )
    raw_messages.append({"role": "user", "content": content})
    return raw_messages


def _tool_error(message: str) -> str:
    return json.dumps({"error": message}, ensure_ascii=False)


def _assistant_tool_message(
    content: str, calls: tuple[ToolCall, ...]
) -> dict[str, Any]:
    """模型的工具请求回填进消息历史(OpenAI 嵌套形状,与 execute 节点一致)。"""
    return {
        "role": "assistant",
        "content": content or None,
        "tool_calls": [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": call.arguments},
            }
            for call in calls
        ],
    }


def _tool_message(call_id: str, output: str) -> dict[str, Any]:
    return {"role": "tool", "tool_call_id": call_id, "content": output}


async def _execute_calls(
    messages: list[dict[str, Any]],
    toolkit,
    calls: tuple[ToolCall, ...],
    policies: list[dict[str, str]] | None,
    confirmations: tool_confirmations.ConfirmationRecorder | None = None,
    *,
    hooks: list[dict[str, Any]] | None = None,
    hook_base: dict[str, Any] | None = None,
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """执行一轮工具调用:回填 tool 消息,逐个产出 ("tool", ...) 事件。

    risk=write 且提供确认通道时**不执行**:落 pending 确认,帧里带
    confirmation_id/expires_at(前端出确认卡片),回喂"等用户确认"给模型。

    P1-B:hooks 为该账号的 hook 快照(调用方加载),hook_base 提供请求体的
    account/conversation/run 字段。PreToolUse 在策略之前(deny 不落 pending),
    PostToolUse 只把 note 追加到回喂内容。
    """
    base = hook_base or {}
    for call in calls:
        # 远端工具箱回旧枚举字符串,本机注册表回 ToolRisk;统一成枚举再求值。
        risk = str(toolkit.risk(call.name))
        # P1-B:PreToolUse 先于审批策略——hook deny 直接短路,不产生确认卡片
        pre = await hooks_service.run_hooks(
            hooks or [],
            HOOK_EVENT_PRE_TOOL_USE,
            build_hook_payload(
                HOOK_EVENT_PRE_TOOL_USE,
                account_id=str(base.get("account_id") or ""),
                conversation_id=base.get("conversation_id"),
                run_id=base.get("run_id"),
                tool=call.name,
                arguments=call.arguments,
            ),
        )
        duration_ms = 0
        error_code: str | None = None
        extra: dict[str, str] = {}
        executed = False
        hook_denied = pre.decision is HookDecision.DENY
        decision = approval_service.ApprovalAction.DENY
        if hook_denied:
            # hook 拒绝:不执行、不落 pending,审批策略也不再求值
            output = _tool_error(f"hook denied: {pre.reason}")
        else:
            # 参数级规则(§4/§6.1):命中显式 auto 的工具按已授权执行,不再出确认卡片。
            rule = approval_service.match_rule(policies, call.name, call.arguments)
            explicit_auto = rule is not None and (
                str(rule.get("action", "")).lower() == "auto"
            )
            decision = approval_service.decide(
                policies, call.name, ToolRisk(risk), call.arguments
            )
            if decision is approval_service.ApprovalAction.DENY:
                output = _tool_error(f"工具 {call.name} 被账号审批策略禁止使用")
            elif (
                decision is approval_service.ApprovalAction.CONFIRM and risk != "write"
            ):
                # DANGER 不切流给对话:回喂错误让模型引导走任务(任务里有确认闸)
                output = _tool_error(
                    "危险操作不允许在对话中执行,请提示用户改用「任务」发送"
                )
            elif risk == "write":
                if explicit_auto:
                    # 账号策略/会话授权显式放行(§4):按已授权执行,不落卡片。
                    # 与确认分支同一口径带上 tool_call_id:tool-service 按它去重,
                    # 审计行也能对回这次模型调用。
                    started = time.perf_counter()
                    output = await toolkit.execute(
                        call.name,
                        call.arguments,
                        approved=True,
                        tool_call_id=call.id or None,
                    )
                    executed = True
                    duration_ms = int((time.perf_counter() - started) * 1000)
                # 写操作就地确认:不执行,只落 pending 并让前端出卡片
                elif confirmations is None:
                    output = _tool_error(
                        "写操作需要用户确认,当前对话不支持就地确认,"
                        "请提示用户改用「任务」发送"
                    )
                else:
                    pending = await confirmations.record(
                        tool_call_id=call.id,
                        tool_name=call.name,
                        risk=risk,
                        arguments=call.arguments,
                    )
                    output = tool_confirmations.pending_tool_output(call.name)
                    error_code = tool_confirmations.ERROR_CONFIRMATION_REQUIRED
                    extra = pending.frame_fields()
            else:
                started = time.perf_counter()
                # 走到这里的只有 READ(WRITE 上面已转确认、DANGER 在对话里不暴露),
                # approved 恒 False 即可;tool-service 侧仍有风险下限兜底。
                output = await toolkit.execute(
                    call.name, call.arguments, approved=False
                )
                executed = True
                duration_ms = int((time.perf_counter() - started) * 1000)
        if executed:
            # P1-B:PostToolUse 在真正执行之后;note 只追加到回喂给模型的内容
            post = await hooks_service.run_hooks(
                hooks or [],
                HOOK_EVENT_POST_TOOL_USE,
                build_hook_payload(
                    HOOK_EVENT_POST_TOOL_USE,
                    account_id=str(base.get("account_id") or ""),
                    conversation_id=base.get("conversation_id"),
                    run_id=base.get("run_id"),
                    tool=call.name,
                    arguments=call.arguments,
                    result=output,
                ),
            )
            output = append_hook_note(output, post)
        messages.append(_tool_message(call.id, output))
        result_fields = tool_result_fields(output)
        payload: dict[str, Any] = {
            "name": call.name,
            "arguments": call.arguments,
            "ok": not is_tool_error(output),
            "risk": risk,
            "decision": "hook_denied"
            if hook_denied
            else ("confirm" if extra else _DECISION_TEXT[decision]),
            "error_code": error_code
            if error_code is not None
            else parse_tool_error(output),
            "duration_ms": duration_ms,
            "result_chars": len(output),
            "truncated": result_fields.get("truncated"),
        }
        payload.update(extra)
        yield ("tool", payload)


async def run_tool_loop(
    llm: LLMClient,
    messages: list[dict[str, Any]],
    toolkit,
    *,
    policies: list[dict[str, str]] | None = None,
    stream: bool = False,
    confirmations: tool_confirmations.ConfirmationRecorder | None = None,
    hooks: list[dict[str, Any]] | None = None,
    hook_base: dict[str, Any] | None = None,
) -> AsyncIterator[tuple[str, dict[str, Any] | str]]:
    """对话内 function-calling 循环(只读 + 受控写,§6.7)。

    产出 ("tool", {name, arguments, ok, risk, error_code, duration_ms}) 事件
    供流式层转发;正文的产法由 ``stream`` 决定:

    - ``stream=False``(answer() 用):每轮 ``complete`` 一次拿全文,最终一轮产出
      ("content", 正文);
    - ``stream=True``(对话流式用):每轮消费 ``stream_events``,收到正文增量立刻
      产出 ("delta", {"text": ...}) 原样转发(不重切);收到工具调用就执行工具、
      进入下一轮,某轮没有工具调用即最终正文轮,直接返回——正文已经实时下发。

    READ 工具自动执行;**WRITE 工具就地确认**(不执行,落 pending 并把
    confirmation_id 交给前端;confirmations 为空时退回"改用任务"提示);
    **危险操作(DANGER)不执行**,
    回喂错误文本引导走任务路径(对话没有审批流);账号策略 ``deny`` 的工具同样不执行。
    轮次达上限仍在要工具时,再要一次"不带工具"的收束调用,避免已执行的
    工具白跑、正文为空;真拿不到正文再用最后一轮输出兜底(仅非流式)。
    """
    schemas = toolkit.schemas()
    last_text = ""
    for _ in range(MAX_CHAT_TOOL_ROUNDS):
        if stream:
            text, calls = "", ()
            async for event in llm.stream_events(messages, tools=schemas):
                if event.reasoning:
                    # 推理模型的思考内容:单独转发,让界面在静默期有反馈
                    yield "thinking", {"text": event.reasoning}
                if event.text:
                    text += event.text
                    yield "delta", {"text": event.text}
                if event.tool_calls:
                    calls = event.tool_calls
            if not calls:
                # 最终正文轮:正文已边产出边下发,这里不再补发
                return
        else:
            reply = await llm.complete(messages, tools=schemas)
            text, calls = reply.content, reply.tool_calls
            if not calls:
                yield "content", strip_tool_markup(reply.content)
                return
            last_text = text or last_text
        messages.append(_assistant_tool_message(text, calls))
        async for item in _execute_calls(
            messages,
            toolkit,
            calls,
            policies,
            confirmations,
            hooks=hooks,
            hook_base=hook_base,
        ):
            yield item
    # 轮次用尽仍在要工具:补一次不带工具的收束,让已执行的结果落到正文里
    if stream:
        async for event in llm.stream_events(messages):
            if event.reasoning:
                yield "thinking", {"text": event.reasoning}
            if event.text:
                yield "delta", {"text": event.text}
        return
    reply = await llm.complete(messages)
    last_text = reply.content or last_text
    yield "content", strip_tool_markup(last_text)


async def answer(
    session: AsyncSession,
    llm: LLMClient,
    message: ChatMessage,
    toolkit=None,
    *,
    reference_note: str = "",
    policies: list[dict[str, str]] | None = None,
    context: ChatPromptContext | None = None,
    settings: Settings | None = None,
    reference_context: str = "",
    confirmations: tool_confirmations.ConfirmationRecorder | None = None,
    hooks: list[dict[str, Any]] | None = None,
    hook_base: dict[str, Any] | None = None,
) -> str:
    """给一条用户消息生成直接回复(一次拿全文,非流式路径)。

    toolkit 为空(未配置工具)时行为与原先完全一致:单轮直答。
    context 为空时只带近期原文(旧行为);服务层会传入压缩摘要与记忆召回。
    settings 非空时按其中的多模态预算注入图片附件(P1-G §7)。
    """
    messages = await prompt(
        session,
        message,
        reference_note=reference_note,
        context=context,
        settings=settings,
        reference_context=reference_context,
    )
    if toolkit is None or len(toolkit) == 0:
        reply = await llm.complete(messages)
        return reply.content
    final = ""
    async for kind, payload in run_tool_loop(
        llm,
        messages,
        toolkit,
        policies=policies,
        confirmations=confirmations,
        hooks=hooks,
        hook_base=hook_base,
    ):
        if kind == "content":
            final = str(payload)
    return final
