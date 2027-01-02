"""轮级 / 会话级统计聚合(纯函数,便于单测与复用)。

输入是逐调用 ``UsageSample``(已带缓存与计时字段),输出是 SSE ``stats`` 帧、
持久化快照与会话聚合接口共用的 JSON 形状。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from agent_orchestrator.services.usage import UsageSample


def _cost_or_none(values: Sequence[float | None]) -> float | None:
    present = [float(value) for value in values if value is not None]
    if not present:
        return None
    return round(sum(present), 6)


def build_turn_stats(
    samples: Sequence[UsageSample],
    *,
    turn_started_at: float | None = None,
    first_token_at: float | None = None,
    first_text_at: float | None = None,
    tool_calls: int = 0,
    tool_ms: int = 0,
    context_breakdown: dict[str, Any] | None = None,
    context_window_tokens: int | None = None,
) -> dict[str, Any] | None:
    """把一轮内的逐调用样本聚合成统计快照;无样本时返回 None。"""
    if not samples:
        return None
    prompt = sum(sample.prompt_tokens for sample in samples)
    completion = sum(sample.completion_tokens for sample in samples)
    total = sum(sample.total_tokens for sample in samples)
    cache_read = sum(sample.cache_read_tokens for sample in samples)
    cache_write = sum(sample.cache_write_tokens for sample in samples)
    cost_usd = _cost_or_none([sample.cost_usd for sample in samples])
    model_ms = sum(max(0, sample.latency_ms or 0) for sample in samples)

    # 只纳入「流式 + 有效解码时长 + 非负输出」的调用对,避免不完整调用污染 TPS。
    valid_generation = [
        sample
        for sample in samples
        if sample.stream
        and sample.generation_ms is not None
        and sample.generation_ms > 0
        and sample.completion_tokens >= 0
    ]
    generation_ms = (
        sum(sample.generation_ms or 0 for sample in valid_generation)
        if valid_generation
        else None
    )
    # 有效解码子集的输出 token:与 generation_ms 同口径,供会话级加权 TPS 复用;
    # 不能拿 tokens.completion(含非流式/无效计时调用)当分子。
    generated_tokens = (
        sum(sample.completion_tokens for sample in valid_generation)
        if valid_generation
        else 0
    )
    tps: float | None = None
    if generation_ms:
        tps = round(generated_tokens / (generation_ms / 1000), 1)

    ttft_ms: int | None = None
    if turn_started_at is not None and first_token_at is not None:
        ttft_ms = max(0, round((first_token_at - turn_started_at) * 1000))
    first_text_ms: int | None = None
    if turn_started_at is not None and first_text_at is not None:
        first_text_ms = max(0, round((first_text_at - turn_started_at) * 1000))

    last = samples[-1]
    context_used = last.prompt_tokens + last.completion_tokens
    ratio: float | None = None
    if context_window_tokens and context_window_tokens > 0:
        ratio = round(context_used / context_window_tokens, 4)

    by_model: dict[str, dict[str, Any]] = {}
    for sample in samples:
        key = sample.model or "unknown"
        bucket = by_model.setdefault(
            key,
            {
                "model": key,
                "calls": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "cache_read_tokens": 0,
                "cache_write_tokens": 0,
                "cost_usd": None,
            },
        )
        bucket["calls"] += 1
        bucket["prompt_tokens"] += sample.prompt_tokens
        bucket["completion_tokens"] += sample.completion_tokens
        bucket["total_tokens"] += sample.total_tokens
        bucket["cache_read_tokens"] += sample.cache_read_tokens
        bucket["cache_write_tokens"] += sample.cache_write_tokens
        if sample.cost_usd is not None:
            bucket["cost_usd"] = round(
                float(bucket["cost_usd"] or 0.0) + float(sample.cost_usd), 6
            )

    return {
        "model": last.model or "unknown",
        "calls": len(samples),
        "tool_calls": max(0, int(tool_calls)),
        "ttft_ms": ttft_ms,
        "first_text_ms": first_text_ms,
        "model_ms": model_ms,
        "tool_ms": max(0, int(tool_ms)),
        "generation_ms": generation_ms,
        "generated_tokens": generated_tokens,
        "tps": tps,
        "tokens": {
            "prompt": prompt,
            "completion": completion,
            "total": total,
            "cache_read": cache_read,
            "cache_write": cache_write,
            "uncached_input": max(0, prompt - cache_read - cache_write),
            "cache_hit_rate": round(cache_read / prompt, 4) if prompt > 0 else None,
            "cost_usd": cost_usd,
        },
        "context": {
            "used_tokens": context_used,
            "window_tokens": context_window_tokens,
            "ratio": ratio,
            "breakdown": context_breakdown,
        },
        "by_model": list(by_model.values()),
    }


def _merge_by_model(
    turns: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for turn in turns:
        for entry in turn.get("by_model") or []:
            if not isinstance(entry, dict):
                continue
            key = str(entry.get("model") or "unknown")
            bucket = merged.setdefault(
                key,
                {
                    "model": key,
                    "calls": 0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "cache_read_tokens": 0,
                    "cache_write_tokens": 0,
                    "cost_usd": None,
                },
            )
            for field in (
                "calls",
                "prompt_tokens",
                "completion_tokens",
                "total_tokens",
                "cache_read_tokens",
                "cache_write_tokens",
            ):
                bucket[field] += int(entry.get(field) or 0)
            cost = entry.get("cost_usd")
            if cost is not None:
                bucket["cost_usd"] = round(
                    float(bucket["cost_usd"] or 0.0) + float(cost), 6
                )
    return list(merged.values())


def aggregate_conversation_stats(
    conversation_id: str,
    turns: Sequence[dict[str, Any]],
    *,
    completed_turns: int | None = None,
) -> dict[str, Any]:
    """会话级聚合:token / 耗时求和,TTFT 取有值轮次平均,TPS 用总 token / 总时长。"""
    prompt = sum(int((turn.get("tokens") or {}).get("prompt") or 0) for turn in turns)
    completion = sum(
        int((turn.get("tokens") or {}).get("completion") or 0) for turn in turns
    )
    total = sum(int((turn.get("tokens") or {}).get("total") or 0) for turn in turns)
    cache_read = sum(
        int((turn.get("tokens") or {}).get("cache_read") or 0) for turn in turns
    )
    cache_write = sum(
        int((turn.get("tokens") or {}).get("cache_write") or 0) for turn in turns
    )
    cost_usd = _cost_or_none(
        [
            (turn.get("tokens") or {}).get("cost_usd")
            for turn in turns
            if (turn.get("tokens") or {}).get("cost_usd") is not None
        ]
    )
    ttfts = [int(turn["ttft_ms"]) for turn in turns if turn.get("ttft_ms") is not None]
    valid_generation = [
        turn
        for turn in turns
        if turn.get("generation_ms") is not None and int(turn["generation_ms"]) > 0
    ]
    generation_ms = (
        sum(int(turn["generation_ms"]) for turn in valid_generation)
        if valid_generation
        else 0
    )
    tps: float | None = None
    if generation_ms > 0:
        generated_tokens = sum(
            int(turn["generated_tokens"])
            if turn.get("generated_tokens") is not None
            else int((turn.get("tokens") or {}).get("completion") or 0)
            for turn in valid_generation
        )
        tps = round(generated_tokens / (generation_ms / 1000), 1)
    context: dict[str, Any] | None = None
    for turn in reversed(turns):
        candidate = turn.get("context")
        if isinstance(candidate, dict):
            context = candidate
            break
    return {
        "conversation_id": conversation_id,
        "turns": completed_turns if completed_turns is not None else len(turns),
        "steps": sum(int(turn.get("tool_calls") or 0) for turn in turns),
        "model_ms": sum(int(turn.get("model_ms") or 0) for turn in turns),
        "tool_ms": sum(int(turn.get("tool_ms") or 0) for turn in turns),
        "avg_ttft_ms": round(sum(ttfts) / len(ttfts)) if ttfts else None,
        "tps": tps,
        "tokens": {
            "prompt": prompt,
            "completion": completion,
            "total": total,
            "cache_read": cache_read,
            "cache_write": cache_write,
            "uncached_input": max(0, prompt - cache_read - cache_write),
            "cache_hit_rate": round(cache_read / prompt, 4) if prompt > 0 else None,
            "cost_usd": cost_usd,
        },
        "by_model": _merge_by_model(turns),
        "context": context,
    }
