"""fetch 的 prompt 定向抽取:网关调用形状、错误映射与执行器集成(零网络)。"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from tool_service.services.executors.fetch_prompt import (
    COMPLETIONS_PATH,
    GatewayPromptExtractor,
    PromptError,
)
from tool_service.services.executors.http import HttpToolExecutor


def _extractor(handler: Any, **kwargs: Any) -> GatewayPromptExtractor:
    return GatewayPromptExtractor(
        "http://llm-gateway:8003",
        internal_secret="sec",
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


async def test_prompt_extractor_calls_gateway_with_identity_headers() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"content": "  答案在这里  "})

    extractor = _extractor(handler, model="cheap-model")
    try:
        answer = await extractor.extract(
            "acct-1",
            prompt="这篇讲了什么",
            url="https://example.com/post",
            text="# 标题\n正文内容",
        )
    finally:
        await extractor.aclose()

    assert answer == "答案在这里"
    request = captured[0]
    assert request.url.path == COMPLETIONS_PATH
    assert request.headers["x-account-id"] == "acct-1"
    assert request.headers["x-internal-secret"] == "sec"
    body = json.loads(request.content)
    assert body["model"] == "cheap-model"
    assert body["messages"][0]["role"] == "system"
    user = body["messages"][1]["content"]
    assert "这篇讲了什么" in user
    assert "https://example.com/post" in user
    assert "正文内容" in user


async def test_prompt_extractor_omits_model_when_empty() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"content": "ok"})

    extractor = _extractor(handler)
    try:
        await extractor.extract("a", prompt="p", url="u", text="t")
    finally:
        await extractor.aclose()
    assert "model" not in json.loads(captured[0].content)


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [(500, "tool.upstream_unavailable", True), (400, "tool.fetch_failed", False)],
)
async def test_prompt_extractor_maps_status(
    status: int, code: str, retryable: bool
) -> None:
    extractor = _extractor(lambda request: httpx.Response(status, text="upstream boom"))
    try:
        with pytest.raises(PromptError) as excinfo:
            await extractor.extract("a", prompt="p", url="u", text="t")
    finally:
        await extractor.aclose()
    assert excinfo.value.code == code
    assert excinfo.value.retryable is retryable


async def test_prompt_extractor_maps_timeout_and_bad_json() -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    extractor = _extractor(timeout)
    try:
        with pytest.raises(PromptError) as excinfo:
            await extractor.extract("a", prompt="p", url="u", text="t")
        assert excinfo.value.code == "tool.timeout"
        assert excinfo.value.retryable is True
    finally:
        await extractor.aclose()

    bad_json = _extractor(lambda request: httpx.Response(200, text="not json"))
    try:
        with pytest.raises(PromptError) as excinfo2:
            await bad_json.extract("a", prompt="p", url="u", text="t")
        assert excinfo2.value.code == "tool.fetch_failed"
    finally:
        await bad_json.aclose()

    empty = _extractor(lambda request: httpx.Response(200, json={"content": "  "}))
    try:
        with pytest.raises(PromptError):
            await empty.extract("a", prompt="p", url="u", text="t")
    finally:
        await empty.aclose()


class _FakeFetcher:
    def __init__(self) -> None:
        self.calls = 0

    async def get(self, url: str) -> dict[str, Any]:
        self.calls += 1
        return {
            "url": url,
            "final_url": url,
            "status": 200,
            "content_type": "text/html",
            "bytes": 10,
            "truncated": False,
            "extracted": True,
            "title": "t",
            "description": None,
            "links": [],
            "text": "# 正文",
        }


class _FakePrompter:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def extract(
        self, account_id: str, *, prompt: str, url: str, text: str
    ) -> str:
        self.calls.append(
            {"account_id": account_id, "prompt": prompt, "url": url, "text": text}
        )
        return "抽取的答案"

    async def aclose(self) -> None:
        return None


async def test_executor_attaches_answer_when_prompt_given() -> None:
    fetcher = _FakeFetcher()
    prompter = _FakePrompter()
    executor = HttpToolExecutor(fetcher=fetcher, prompter=prompter)  # type: ignore[arg-type]

    response = await executor.execute(
        "acct-1",
        "fetch",
        {"url": "https://example.com/a", "prompt": "主旨是什么"},
    )

    assert response.ok is True
    assert response.result is not None
    assert response.result["answer"] == "抽取的答案"
    assert response.result["text"] == "# 正文"
    assert prompter.calls == [
        {
            "account_id": "acct-1",
            "prompt": "主旨是什么",
            "url": "https://example.com/a",
            "text": "# 正文",
        }
    ]


async def test_executor_without_prompt_skips_prompter() -> None:
    prompter = _FakePrompter()
    executor = HttpToolExecutor(
        fetcher=_FakeFetcher(),
        prompter=prompter,  # type: ignore[arg-type]
    )
    response = await executor.execute("a", "fetch", {"url": "https://example.com/a"})
    assert response.ok is True
    assert "answer" not in (response.result or {})
    assert prompter.calls == []


async def test_executor_prompt_without_prompter_is_unavailable() -> None:
    executor = HttpToolExecutor(fetcher=_FakeFetcher())  # type: ignore[arg-type]
    response = await executor.execute(
        "a", "fetch", {"url": "https://example.com/a", "prompt": "主旨"}
    )
    assert response.ok is False
    assert response.error is not None
    assert response.error.code == "tool.executor_unavailable"


async def test_executor_maps_prompt_error() -> None:
    class _FailingPrompter:
        async def extract(self, account_id: str, **kwargs: Any) -> str:
            raise PromptError("tool.timeout", "超时", retryable=True)

        async def aclose(self) -> None:
            return None

    executor = HttpToolExecutor(
        fetcher=_FakeFetcher(),
        prompter=_FailingPrompter(),  # type: ignore[arg-type]
    )
    response = await executor.execute(
        "a", "fetch", {"url": "https://example.com/a", "prompt": "主旨"}
    )
    assert response.ok is False
    assert response.error is not None
    assert response.error.code == "tool.timeout"
    assert response.error.retryable is True
