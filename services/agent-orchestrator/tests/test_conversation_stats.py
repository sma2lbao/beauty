"""会话统计端到端:SSE stats 帧、消息回放挂载、会话聚合接口与重写更新。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from agent_orchestrator.services import usage as usage_service
from agent_orchestrator.services.llm import LLMReply, LLMStreamEvent
from common.errors import UpstreamError

from tests.conftest import ACCOUNT, OTHER, FakeLLM, _client
from tests.support.conversations import (
    _create_conversation,
    _messages,
    _post_message,
    _sse_events,
    _stream_message,
)


class _StreamUsageFake(FakeLLM):
    """每次流式调用记一条带缓存/计时字段的样本(模拟网关 usage)。"""

    async def stream_events(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> AsyncIterator[LLMStreamEvent]:
        usage_service.record(
            usage_service.UsageSample(
                model="fake-model",
                prompt_tokens=1000,
                completion_tokens=100,
                total_tokens=1100,
                cost_usd=0.001,
                cache_read_tokens=800,
                cache_write_tokens=0,
                ttft_ms=120,
                latency_ms=400,
                generation_ms=300,
                stream=True,
            )
        )
        async for event in super().stream_events(
            messages,
            model=model,
            tools=tools,
            response_format=response_format,
        ):
            yield event


class _NonStreamUsageFake(FakeLLM):
    """非流式调用只记 latency(没有首 token / 解码时长)。"""

    async def complete(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> LLMReply:
        usage_service.record(
            usage_service.UsageSample(
                model="fake-model",
                prompt_tokens=50,
                completion_tokens=20,
                total_tokens=70,
                latency_ms=250,
                stream=False,
            )
        )
        return await super().complete(
            messages, model=model, tools=tools, response_format=response_format
        )


def test_stream_chat_emits_stats_and_persists(tmp_path) -> None:
    fake = _StreamUsageFake(["你好"])
    with _client(tmp_path, fake) as client:
        conversation_id = _create_conversation(client)

        response, events = _stream_message(client, conversation_id, "嗨", mode="chat")

        assert response.status_code == 200
        names = [name for name, _ in events]
        # stats 在 done 之前发一次;delta 仍是逐段下发
        assert names[-2:] == ["stats", "done"]
        assert "delta" in names
        stats = events[-2][1]
        assert stats["calls"] == 1
        assert stats["tool_calls"] == 0
        assert stats["tokens"]["prompt"] == 1000
        assert stats["tokens"]["completion"] == 100
        assert stats["tokens"]["cache_read"] == 800
        assert stats["tokens"]["cache_write"] == 0
        assert stats["tokens"]["uncached_input"] == 200
        assert stats["tokens"]["cache_hit_rate"] == 0.8
        assert stats["tps"] == 333.3
        assert stats["ttft_ms"] is not None and stats["ttft_ms"] >= 0
        assert stats["context"]["used_tokens"] == 1100
        breakdown = stats["context"]["breakdown"]
        assert breakdown is not None
        assert (
            breakdown["system_prompt"]
            + breakdown["tool_definitions"]
            + breakdown["conversation_messages"]
            + breakdown["other"]
            == 1000
        )

        # 消息回放:assistant 带 stats,user 不带
        messages = _messages(client, conversation_id)
        assert messages[0]["stats"] is None
        assert messages[1]["stats"]["tokens"]["total"] == 1100
        assert messages[1]["stats"]["tps"] == 333.3

        # 会话聚合接口
        aggregated = client.get(
            f"/api/v1/conversations/{conversation_id}/stats", headers=ACCOUNT
        )
        assert aggregated.status_code == 200
        body = aggregated.json()
        assert body["turns"] == 1
        assert body["steps"] == 0
        assert body["avg_ttft_ms"] == stats["ttft_ms"]
        assert body["tps"] == 333.3
        assert body["tokens"]["total"] == 1100
        assert body["tokens"]["cache_hit_rate"] == 0.8
        assert body["context"]["used_tokens"] == 1100

        # 账号隔离:其它账号访问聚合接口 404
        denied = client.get(
            f"/api/v1/conversations/{conversation_id}/stats", headers=OTHER
        )
        assert denied.status_code == 404


def test_rewrite_regenerate_replaces_stats(tmp_path) -> None:
    fake = _StreamUsageFake(
        ['{"mode": "chat"}', "第一版", '{"mode": "chat"}', "第二版"]
    )
    with _client(tmp_path, fake) as client:
        conversation_id = _create_conversation(client)
        _, events = _stream_message(client, conversation_id, "同一个问题")
        assert events[-2][0] == "stats"
        assistant_id = _messages(client, conversation_id)[1]["id"]

        response = client.post(
            f"/api/v1/conversations/{conversation_id}/messages/{assistant_id}/rewrite",
            json={},
            headers=ACCOUNT,
        )

        assert response.status_code == 200
        messages = _messages(client, conversation_id)
        assert [message["role"] for message in messages] == ["user", "assistant"]
        assert messages[1]["content"] == "第二版"
        assert messages[1]["stats"]["tokens"]["total"] == 1100
        body = client.get(
            f"/api/v1/conversations/{conversation_id}/stats", headers=ACCOUNT
        ).json()
        # 重写是同一轮的替换:统计行 upsert,不重复累计
        assert body["turns"] == 1
        assert body["tokens"]["total"] == 1100


def test_non_stream_chat_persists_stats(tmp_path) -> None:
    fake = _NonStreamUsageFake(["直接回答"])
    with _client(tmp_path, fake) as client:
        conversation_id = _create_conversation(client)

        result = _post_message(client, conversation_id, "你好", mode="chat")

        stats = result["reply"]["stats"]
        assert stats is not None
        assert stats["tokens"]["total"] == 70
        assert stats["model_ms"] == 250
        # 非流式没有首 token / 解码时长,TTFT/TPS 必须为空而不是伪造
        assert stats["ttft_ms"] is None
        assert stats["tps"] is None
        messages = _messages(client, conversation_id)
        assert messages[1]["stats"]["tokens"]["total"] == 70
        body = client.get(
            f"/api/v1/conversations/{conversation_id}/stats", headers=ACCOUNT
        ).json()
        assert body["turns"] == 1
        assert body["avg_ttft_ms"] is None
        assert body["tps"] is None
        assert body["tokens"]["total"] == 70


def test_conversation_stats_empty_for_old_conversation(tmp_path) -> None:
    with _client(tmp_path, FakeLLM([])) as client:
        conversation_id = _create_conversation(client)
        response = client.get(
            f"/api/v1/conversations/{conversation_id}/stats", headers=ACCOUNT
        )
        assert response.status_code == 200
        body = response.json()
        assert body["turns"] == 0
        assert body["steps"] == 0
        assert body["tokens"]["total"] == 0
        assert body["avg_ttft_ms"] is None
        assert body["context"] is None


def test_rewrite_to_task_drops_failed_turn_stats(tmp_path) -> None:
    """上一轮 chat 失败只留 user 维度统计时,重写并分流成 task 不能残留脏行。"""

    class _FailAfterUsage(FakeLLM):
        async def stream_events(
            self,
            messages: list[dict[str, Any]],
            *,
            model: str | None = None,
            tools: list[dict[str, Any]] | None = None,
            response_format: dict[str, Any] | None = None,
        ) -> AsyncIterator[LLMStreamEvent]:
            usage_service.record(
                usage_service.UsageSample(
                    model="fake-model",
                    prompt_tokens=100,
                    completion_tokens=10,
                    total_tokens=110,
                )
            )
            raise UpstreamError("llm.upstream_error", "上游断了")
            yield LLMStreamEvent()  # pragma: no cover - 保持异步生成器

    fake = _FailAfterUsage(['{"mode": "task"}', "# 执行计划\n- [ ] 做"])
    with _client(tmp_path, fake) as client:
        conversation_id = _create_conversation(client)
        _, events = _stream_message(client, conversation_id, "第一版", mode="chat")
        assert [name for name, _ in events][-2:] == ["stats", "error"]
        before = client.get(
            f"/api/v1/conversations/{conversation_id}/stats", headers=ACCOUNT
        ).json()
        assert before["tokens"]["total"] == 110
        assert before["turns"] == 0  # 失败轮没有 assistant 消息
        user_id = _messages(client, conversation_id)[0]["id"]

        response = client.post(
            f"/api/v1/conversations/{conversation_id}/messages/{user_id}/rewrite",
            json={"content": "改成任务"},
            headers=ACCOUNT,
        )

        assert response.status_code == 200, response.text
        frames = _sse_events(response.text)
        assert frames[0][0] == "meta"
        assert frames[0][1]["mode"] == "run_created"
        after = client.get(
            f"/api/v1/conversations/{conversation_id}/stats", headers=ACCOUNT
        ).json()
        assert after["tokens"]["total"] == 0
        assert after["turns"] == 0
        assert after["avg_ttft_ms"] is None
