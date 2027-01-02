"""上下文用量估算:把传给模型的 messages / tools 按段估算 token 并归一。

只用于界面展示的分项(系统提示词 / 工具定义 / 对话消息);总量以 provider
返回的 ``prompt_tokens`` 为准,分项按比例缩放到总量,UI 上以 ``~`` 标记估算。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any


def _is_cjk(code: int) -> bool:
    return (
        0x4E00 <= code <= 0x9FFF or 0x3040 <= code <= 0x30FF or 0xAC00 <= code <= 0xD7AF
    )


def estimate_text_tokens(text: str) -> int:
    """粗估文本 token:CJK 字符≈1 token,其余≈4 字符/token。"""
    if not text:
        return 0
    cjk = sum(1 for ch in text if _is_cjk(ord(ch)))
    other = len(text) - cjk
    return cjk + (other + 3) // 4


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                parts.append(str(part.get("text") or ""))
        return "\n".join(parts)
    return ""


def _message_tokens(message: dict[str, Any]) -> int:
    tokens = 4  # role / 消息边界开销
    tokens += estimate_text_tokens(_text_of(message.get("content")))
    tool_calls = message.get("tool_calls")
    if tool_calls:
        tokens += estimate_text_tokens(
            json.dumps(tool_calls, ensure_ascii=False, separators=(",", ":"))
        )
    return tokens


def estimate_tool_tokens(tools: Sequence[dict[str, Any]] | None) -> int:
    if not tools:
        return 0
    payload = json.dumps(list(tools), ensure_ascii=False, separators=(",", ":"))
    return 8 + estimate_text_tokens(payload)


def build_context_breakdown(
    messages: Sequence[dict[str, Any]] | None,
    tools: Sequence[dict[str, Any]] | None,
    *,
    prompt_tokens: int | None = None,
) -> dict[str, Any]:
    """估算上下文分项并(可选)按 provider 的 prompt_tokens 归一。

    返回 ``{"system_prompt", "tool_definitions", "conversation_messages",
    "other", "estimated"}``;三项 + other 之和等于 prompt_tokens(若提供)。
    """
    system_prompt = 0
    conversation_messages = 0
    for message in messages or []:
        if not isinstance(message, dict):
            continue
        if message.get("role") == "system":
            system_prompt += _message_tokens(message)
        else:
            conversation_messages += _message_tokens(message)
    tool_definitions = estimate_tool_tokens(tools)
    raw = {
        "system_prompt": max(0, system_prompt),
        "tool_definitions": max(0, tool_definitions),
        "conversation_messages": max(0, conversation_messages),
    }
    raw_total = sum(raw.values())
    if prompt_tokens and prompt_tokens > 0 and raw_total > 0:
        scale = prompt_tokens / raw_total
        scaled = {key: int(round(value * scale)) for key, value in raw.items()}
        other = max(0, prompt_tokens - sum(scaled.values()))
    else:
        scaled = raw
        other = 0
    return {**scaled, "other": other, "estimated": True}
