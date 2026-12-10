"""响应归一化:用量、增量正文、tool_calls 装配(litellm 对象式/dict 式都兼容)。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from llm_gateway import metrics
from llm_gateway.schemas.completions import ToolCall, ToolFunction, UsageOut
from llm_gateway.services.completion_request import _get
from llm_gateway.services.generation_trace import ingested_cost, quantize_usd


def _normalize_tool_calls(message: Any) -> list[ToolCall]:
    """litellm 的 tool_calls 对象/字典 → 归一化 ToolCall;缺字段保守跳过。"""
    calls: list[ToolCall] = []
    for raw in _get(message, "tool_calls") or []:
        function = _get(raw, "function")
        if function is None:
            continue
        calls.append(
            ToolCall(
                id=str(_get(raw, "id") or ""),
                function=ToolFunction(
                    name=str(_get(function, "name") or ""),
                    arguments=str(_get(function, "arguments") or "{}"),
                ),
            )
        )
    return calls


def _record_usage(usage: UsageOut | None, model: str) -> None:
    """token 用量按 input/output 两个方向计入 llm_tokens_total。"""
    if usage is None:
        return
    metrics.observe_llm_tokens(
        model=model, direction="input", tokens=usage.prompt_tokens
    )
    metrics.observe_llm_tokens(
        model=model, direction="output", tokens=usage.completion_tokens
    )


def _bill(
    usage: UsageOut | None, model: str, *, billing_source: str = "platform"
) -> UsageOut | None:
    """给用量补上成本与密钥来源(P0-1):成本只按价目表估算,算不出就留空。

    billing_source 由入口层按 BYOK 解析结果给:平台 key 与账号 key 都按同一
    价目表算成本,区别只在谁承担——用账号 key 的调用成本仍要落库(账号用量页
    需要它),但平台侧应把它视为"非平台支出"。

    契约里的金额按微美元取整(与 usage_events 的 Numeric(12,6) 同口径);
    Langfuse 的成本明细保留计价原始值,便于核对价目表。
    """
    if usage is None:
        return None
    cost = ingested_cost(model, usage)
    return usage.model_copy(
        update={
            "cost_usd": quantize_usd(cost["total"]) if cost is not None else None,
            "billing_source": billing_source,
        }
    )


def _usage(raw: Any) -> UsageOut | None:
    if raw is None:
        return None
    details = _get(raw, "prompt_tokens_details")
    return UsageOut(
        prompt_tokens=getattr(raw, "prompt_tokens", 0) or 0,
        completion_tokens=getattr(raw, "completion_tokens", 0) or 0,
        total_tokens=getattr(raw, "total_tokens", 0) or 0,
        # litellm 把 DeepSeek 的 prompt_cache_hit_tokens、Anthropic 的
        # cache_read/cache_creation 都归一到 prompt_tokens_details。
        cache_read_tokens=int(_get(details, "cached_tokens", 0) or 0),
        cache_write_tokens=int(_get(details, "cache_write_tokens", 0) or 0),
    )


def _delta_text(chunk: Any) -> str:
    """流片里的增量正文;litellm 对象式与 dict 式都要兼容。"""
    choices = _get(chunk, "choices") or []
    if not choices:
        return ""
    delta = _get(choices[0], "delta")
    return str(_get(delta, "content") or "")


def _delta_reasoning(chunk: Any) -> str:
    """流片里的增量推理内容(不计入正文)。

    litellm 把 DeepSeek 的 ``reasoning_content`` 归一到
    ``delta.reasoning_content``;OpenAI 兼容端点有的只给 ``reasoning``,
    两个键都兼容。推理内容单独成片下发,由调用方决定是否展示。
    """
    choices = _get(chunk, "choices") or []
    if not choices:
        return ""
    delta = _get(choices[0], "delta")
    return str(_get(delta, "reasoning_content") or _get(delta, "reasoning") or "")


@dataclass(frozen=True)
class ToolFragment:
    """一片流式响应里新增的工具调参数片段(供进度帧使用)。"""

    index: int
    name: str
    chars: int


class _ToolCallAssembler:
    """流式 tool_calls 装配:litellm 按 index 分片下发,这里合并成完整调用。

    分片规则(OpenAI 兼容):``id``/``name`` 通常只在首片出现,``arguments`` 是字符串
    片段、按到达顺序拼接;对象式与 dict 式分片都要兼容。半截调用不单独下发——
    完整列表只随收尾 done 片整包带出,中途失败时不会有半截 JSON 漏给调用方;
    ``add`` 返回的片段只用于"正在生成参数"的展示进度,不承载调用语义。
    """

    def __init__(self) -> None:
        self._parts: dict[int, dict[str, str]] = {}

    def add(self, chunk: Any) -> list[ToolFragment]:
        """吸收一片流式响应里的 tool_calls 分片,返回本片新增的片段信息。"""
        choices = _get(chunk, "choices") or []
        if not choices:
            return []
        fragments: list[ToolFragment] = []
        delta = _get(choices[0], "delta")
        for raw in _get(delta, "tool_calls") or []:
            index = _get(raw, "index")
            # index 缺省(部分提供商单调用不分片标号)按 0 处理
            resolved = index if isinstance(index, int) else 0
            slot = self._parts.setdefault(
                resolved, {"id": "", "name": "", "arguments": ""}
            )
            call_id = _get(raw, "id")
            if call_id:
                slot["id"] = str(call_id)
            function = _get(raw, "function")
            name = _get(function, "name")
            if name:
                slot["name"] = str(name)
            arguments = _get(function, "arguments")
            added = 0
            if arguments:
                text = str(arguments)
                slot["arguments"] += text
                added = len(text)
            fragments.append(
                ToolFragment(index=resolved, name=slot["name"], chars=added)
            )
        return fragments

    def total_chars(self, index: int) -> int:
        """某个调用已累计的参数字符数(进度帧用)。"""
        slot = self._parts.get(index)
        return len(slot["arguments"]) if slot else 0

    def calls(self) -> list[ToolCall] | None:
        """装配结果:按 index 排序;没有任何分片时返回 None(调用方据 None 省键)。"""
        if not self._parts:
            return None
        return [
            ToolCall(
                id=slot["id"],
                function=ToolFunction(
                    name=slot["name"], arguments=slot["arguments"] or "{}"
                ),
            )
            for _, slot in sorted(self._parts.items())
        ]
