"""轮级/会话级统计聚合与上下文分项估算(纯函数,零网络)。"""

from __future__ import annotations

import pytest
from agent_orchestrator.services.context_usage import (
    build_context_breakdown,
    estimate_text_tokens,
)
from agent_orchestrator.services.turn_stats import (
    aggregate_conversation_stats,
    build_turn_stats,
)
from agent_orchestrator.services.usage import UsageSample


def _sample(**overrides) -> UsageSample:
    values = {
        "model": "m",
        "prompt_tokens": 1000,
        "completion_tokens": 500,
        "total_tokens": 1500,
        "cost_usd": 0.01,
        "cache_read_tokens": 800,
        "cache_write_tokens": 100,
        "ttft_ms": 100,
        "latency_ms": 1000,
        "generation_ms": 1000,
        "stream": True,
    }
    values.update(overrides)
    return UsageSample(**values)


def test_build_turn_stats_weighted_tps_and_cache() -> None:
    samples = [
        _sample(),
        _sample(
            prompt_tokens=2000,
            completion_tokens=1000,
            total_tokens=3000,
            cost_usd=0.02,
            cache_read_tokens=1500,
            cache_write_tokens=0,
            ttft_ms=200,
            latency_ms=21000,
            generation_ms=20000,
        ),
    ]
    stats = build_turn_stats(
        samples,
        turn_started_at=10.0,
        first_token_at=10.15,
        first_text_at=10.2,
        tool_calls=3,
        tool_ms=250,
        context_breakdown={
            "system_prompt": 100,
            "tool_definitions": 50,
            "conversation_messages": 1850,
            "other": 0,
            "estimated": True,
        },
        context_window_tokens=10000,
    )
    assert stats is not None
    assert stats["calls"] == 2
    assert stats["tool_calls"] == 3
    assert stats["ttft_ms"] == 150
    assert stats["first_text_ms"] == 200
    assert stats["model_ms"] == 22000
    assert stats["tool_ms"] == 250
    assert stats["generation_ms"] == 21000
    # 加权:总输出 1500 / 21 秒 ≈ 71.4,不是 (500 + 50) / 2
    assert stats["tps"] == pytest.approx(1500 / 21, abs=0.1)
    assert stats["generated_tokens"] == 1500
    tokens = stats["tokens"]
    assert tokens["prompt"] == 3000
    assert tokens["completion"] == 1500
    assert tokens["cache_read"] == 2300
    assert tokens["cache_write"] == 100
    assert tokens["uncached_input"] == 600
    assert tokens["cache_hit_rate"] == pytest.approx(2300 / 3000, abs=0.001)
    assert tokens["cost_usd"] == pytest.approx(0.03)
    assert stats["context"]["used_tokens"] == 3000
    assert stats["context"]["ratio"] == pytest.approx(0.3)
    assert stats["by_model"][0]["calls"] == 2


def test_build_turn_stats_excludes_non_stream_and_invalid_pairs() -> None:
    samples = [
        _sample(stream=False, generation_ms=None, ttft_ms=None, latency_ms=500),
        _sample(generation_ms=0, completion_tokens=999),
        _sample(generation_ms=1000, completion_tokens=100),
    ]
    stats = build_turn_stats(samples)
    assert stats is not None
    assert stats["generation_ms"] == 1000
    assert stats["tps"] == 100.0
    assert stats["ttft_ms"] is None
    assert stats["model_ms"] == 2500


def test_build_turn_stats_returns_none_without_samples() -> None:
    assert build_turn_stats([]) is None


def test_build_turn_stats_cost_is_none_when_all_unpriced() -> None:
    stats = build_turn_stats([_sample(cost_usd=None)])
    assert stats is not None
    assert stats["tokens"]["cost_usd"] is None


def test_conversation_tps_uses_valid_decode_tokens_only() -> None:
    """混合调用轮次:非流式/无效计时的输出 token 不能进 TPS 分子。"""
    samples = [
        _sample(
            completion_tokens=100,
            total_tokens=1100,
            generation_ms=1000,
            stream=True,
        ),
        _sample(
            completion_tokens=500,
            total_tokens=1500,
            generation_ms=None,
            stream=False,
        ),
    ]
    turn = build_turn_stats(samples)
    assert turn is not None
    assert turn["tps"] == 100.0
    assert turn["generated_tokens"] == 100
    assert turn["tokens"]["completion"] == 600

    aggregated = aggregate_conversation_stats("c1", [turn], completed_turns=1)
    # 会话级必须与单轮同口径:100 / 1s,而不是 600 / 1s
    assert aggregated["tps"] == 100.0


def test_context_breakdown_scales_to_prompt_tokens() -> None:
    messages = [
        {"role": "system", "content": "你是助手"},
        {"role": "user", "content": "hello world " * 20},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "search", "arguments": '{"q": "abc"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "结果"},
    ]
    tools = [
        {
            "type": "function",
            "function": {
                "name": "search",
                "description": "搜索知识库",
                "parameters": {
                    "type": "object",
                    "properties": {"q": {"type": "string"}},
                },
            },
        }
    ]
    breakdown = build_context_breakdown(messages, tools, prompt_tokens=500)
    assert breakdown["system_prompt"] > 0
    assert breakdown["tool_definitions"] > 0
    assert breakdown["conversation_messages"] > 0
    assert breakdown["estimated"] is True
    assert (
        breakdown["system_prompt"]
        + breakdown["tool_definitions"]
        + breakdown["conversation_messages"]
        + breakdown["other"]
        == 500
    )


def test_context_breakdown_without_authoritative_prompt() -> None:
    breakdown = build_context_breakdown(
        [{"role": "user", "content": "你好"}], None, prompt_tokens=None
    )
    assert breakdown["other"] == 0
    assert breakdown["tool_definitions"] == 0
    assert breakdown["system_prompt"] == 0
    assert breakdown["conversation_messages"] > 0


def test_estimate_text_tokens_handles_cjk_and_ascii() -> None:
    assert estimate_text_tokens("") == 0
    assert estimate_text_tokens("你好") == 2
    assert estimate_text_tokens("abcd") == 1


def test_aggregate_conversation_stats() -> None:
    turns = [
        {
            "model": "m1",
            "calls": 1,
            "tool_calls": 2,
            "ttft_ms": 100,
            "model_ms": 1000,
            "tool_ms": 300,
            "generation_ms": 1000,
            "generated_tokens": 100,
            "tps": 100.0,
            "tokens": {
                "prompt": 1000,
                "completion": 100,
                "total": 1100,
                "cache_read": 800,
                "cache_write": 0,
                "cost_usd": 0.01,
            },
            "context": {
                "used_tokens": 1100,
                "window_tokens": 10000,
                "ratio": 0.11,
                "breakdown": None,
            },
            "by_model": [
                {
                    "model": "m1",
                    "calls": 1,
                    "prompt_tokens": 1000,
                    "completion_tokens": 100,
                    "total_tokens": 1100,
                    "cache_read_tokens": 800,
                    "cache_write_tokens": 0,
                    "cost_usd": 0.01,
                }
            ],
        },
        {
            "model": "m2",
            "calls": 1,
            "tool_calls": 1,
            "ttft_ms": None,
            "model_ms": 2000,
            "tool_ms": 100,
            "generation_ms": None,
            "generated_tokens": 0,
            "tps": None,
            "tokens": {
                "prompt": 2000,
                "completion": 200,
                "total": 2200,
                "cache_read": 0,
                "cache_write": 0,
                "cost_usd": None,
            },
            "context": None,
            "by_model": [
                {
                    "model": "m2",
                    "calls": 1,
                    "prompt_tokens": 2000,
                    "completion_tokens": 200,
                    "total_tokens": 2200,
                    "cache_read_tokens": 0,
                    "cache_write_tokens": 0,
                    "cost_usd": None,
                }
            ],
        },
    ]
    stats = aggregate_conversation_stats("c1", turns, completed_turns=2)
    assert stats["conversation_id"] == "c1"
    assert stats["turns"] == 2
    assert stats["steps"] == 3
    assert stats["model_ms"] == 3000
    assert stats["tool_ms"] == 400
    assert stats["avg_ttft_ms"] == 100
    # 只有第一轮有有效解码时长 → TPS = 100 / 1s
    assert stats["tps"] == 100.0
    tokens = stats["tokens"]
    assert tokens["prompt"] == 3000
    assert tokens["completion"] == 300
    assert tokens["total"] == 3300
    assert tokens["cache_read"] == 800
    assert tokens["uncached_input"] == 2200
    assert tokens["cache_hit_rate"] == pytest.approx(800 / 3000, abs=0.001)
    assert tokens["cost_usd"] == pytest.approx(0.01)
    assert {entry["model"] for entry in stats["by_model"]} == {"m1", "m2"}
    assert stats["context"]["used_tokens"] == 1100


def test_aggregate_conversation_stats_empty() -> None:
    stats = aggregate_conversation_stats("c1", [], completed_turns=0)
    assert stats["turns"] == 0
    assert stats["steps"] == 0
    assert stats["avg_ttft_ms"] is None
    assert stats["tps"] is None
    assert stats["tokens"]["total"] == 0
    assert stats["tokens"]["cache_hit_rate"] is None
    assert stats["context"] is None
