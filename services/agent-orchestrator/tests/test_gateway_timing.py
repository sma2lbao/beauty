"""GatewayClient 调用计时:流式 TTFT/latency/generation 与非流式 latency。"""

from __future__ import annotations

import json

import httpx
from agent_orchestrator.services import usage as usage_service
from agent_orchestrator.services.llm import GatewayClient


async def test_gateway_client_stream_records_cache_and_timing() -> None:
    """流式调用:缓存字段与 TTFT/latency/generation 计时进入用量样本。"""
    frames = [
        {"delta": "先查"},
        {"delta": "一下"},
        {
            "done": True,
            "content": "先查一下",
            "model": "m",
            "usage": {
                "prompt_tokens": 10,
                "completion_tokens": 5,
                "total_tokens": 15,
                "cache_read_tokens": 6,
                "cache_write_tokens": 2,
                "cost_usd": 0.001,
            },
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        body = "".join(
            f"data: {json.dumps(frame, ensure_ascii=False)}\n\n" for frame in frames
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=body.encode(),
        )

    collector = usage_service.UsageCollector()
    token = usage_service.bind(collector)
    client = GatewayClient("http://test", transport=httpx.MockTransport(handler))
    try:
        events = [
            event
            async for event in client.stream_events([{"role": "user", "content": "hi"}])
        ]
    finally:
        usage_service.unbind(token)
        await client.aclose()
    assert [event.text for event in events] == ["先查", "一下"]
    assert len(collector.samples) == 1
    sample = collector.samples[0]
    assert sample.cache_read_tokens == 6
    assert sample.cache_write_tokens == 2
    assert sample.stream is True
    assert sample.ttft_ms is not None and sample.ttft_ms >= 0
    assert sample.latency_ms is not None and sample.latency_ms >= sample.ttft_ms
    assert sample.generation_ms is not None and sample.generation_ms >= 0


async def test_gateway_client_complete_records_latency_without_ttft() -> None:
    """非流式调用只记录 latency;TTFT/TPS 无增量时间点,保持为空。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "m",
                "content": "你好",
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 5,
                    "total_tokens": 15,
                    "cache_read_tokens": 4,
                },
            },
        )

    collector = usage_service.UsageCollector()
    token = usage_service.bind(collector)
    client = GatewayClient("http://test", transport=httpx.MockTransport(handler))
    try:
        await client.complete([{"role": "user", "content": "hi"}])
    finally:
        usage_service.unbind(token)
        await client.aclose()
    assert len(collector.samples) == 1
    sample = collector.samples[0]
    assert sample.cache_read_tokens == 4
    assert sample.stream is False
    assert sample.latency_ms is not None and sample.latency_ms >= 0
    assert sample.ttft_ms is None
    assert sample.generation_ms is None


# ---- BYOK 头注入:账号来自 contextvars,内部密钥来自配置 ----
