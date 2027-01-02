"""llm-gateway HTTP 客户端:网关调用、重试/退避、用量与错误映射。

从 services/llm.py 拆出(门面仍由 llm.py 全量重导出):这里只依赖 llm_models
里的值对象与绑定,负责把所有上游失败统一映射成 UpstreamError(502)。
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx
from common.errors import UpstreamError
from common.logging import current_context, get_logger
from common.middleware import inject_request_headers
from common.security import ACCOUNT_HEADER, SECRET_HEADER

from agent_orchestrator import metrics
from agent_orchestrator.services import usage as usage_service
from agent_orchestrator.services.llm_models import (
    LLMReply,
    LLMStreamEvent,
    ToolCall,
    ToolCallProgress,
    current_model,
    notify_fallbacks,
)

# 可重试状态:P0-7 语义是"上游临时故障",429 限流 + 5xx 网关/上游故障
_RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})


def _upstream_error(
    code: str, message: str, *, status: int | None = None
) -> UpstreamError:
    """构造上游错误并计数(P2 指标:按 provider/code 统计网关失败)。"""
    metrics.observe_llm_error(provider="llm-gateway", code=code)
    details = {"status": status} if status is not None else None
    return UpstreamError(code, message, details=details)


def _error_detail(resp: httpx.Response) -> dict[str, str]:
    """网关错误也是统一契约 {"code","message"}(架构 §11),能解析则透传。"""
    try:
        data = resp.json()
    except ValueError:
        data = {}
    return {
        "code": data.get("code") or "llm.upstream_error",
        "message": data.get("message") or f"模型网关返回 {resp.status_code}",
    }


def _parse_tool_calls(payload: list[dict[str, Any]] | None) -> tuple[ToolCall, ...]:
    """网关的嵌套 tool_calls → 扁平 ToolCall(调用方用起来更顺手)。"""
    calls: list[ToolCall] = []
    for raw in payload or []:
        function = raw.get("function") or {}
        calls.append(
            ToolCall(
                id=str(raw.get("id") or ""),
                name=str(function.get("name") or ""),
                arguments=str(function.get("arguments") or "{}"),
            )
        )
    return tuple(calls)


def _parse_tool_progress(payload: Any) -> ToolCallProgress | None:
    """网关的工具参数进度帧 → ToolCallProgress;形状不对直接忽略。"""
    if not isinstance(payload, dict):
        return None
    index = payload.get("index")
    chars = payload.get("chars")
    return ToolCallProgress(
        index=index if isinstance(index, int) else 0,
        name=str(payload.get("name") or ""),
        chars=chars if isinstance(chars, int) and chars >= 0 else 0,
    )


def _nonneg_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _parse_usage(
    raw: Any,
    model: str | None,
    *,
    ttft_ms: int | None = None,
    latency_ms: int | None = None,
    generation_ms: int | None = None,
    stream: bool = True,
) -> usage_service.UsageSample | None:
    """网关 usage 三件套 → 用量样本(P0-1:计入 usage_events 的原始数据)。"""
    if not isinstance(raw, dict):
        return None
    try:
        prompt = int(raw.get("prompt_tokens") or 0)
        completion = int(raw.get("completion_tokens") or 0)
        total = int(raw.get("total_tokens") or (prompt + completion))
    except (TypeError, ValueError):
        return None
    if prompt == 0 and completion == 0:
        return None
    try:
        raw_cost = raw.get("cost_usd")
        cost = float(raw_cost) if raw_cost is not None else None
    except (TypeError, ValueError):
        cost = None
    source = raw.get("billing_source")
    return usage_service.UsageSample(
        model=str(model or "unknown"),
        prompt_tokens=max(prompt, 0),
        completion_tokens=max(completion, 0),
        total_tokens=max(total, 0),
        cost_usd=cost,
        billing_source=source if source in ("platform", "byok") else "platform",
        cache_read_tokens=_nonneg_int(raw.get("cache_read_tokens")),
        cache_write_tokens=_nonneg_int(raw.get("cache_write_tokens")),
        ttft_ms=ttft_ms,
        latency_ms=latency_ms,
        generation_ms=generation_ms,
        stream=stream,
    )


def _identity_headers_hook(
    internal_secret: str,
) -> Callable[[httpx.Request], Awaitable[None]]:
    """出站钩子:先透传 request_id/traceparent,再补账号与内部密钥。

    llm-gateway 按账号解析 BYOK 密钥,依赖 X-Account-Id + X-Internal-Secret 两个头;
    账号取当前 contextvars(请求/job 边界由 api/deps 与 jobs_worker 绑定),内部密钥取
    本服务配置。两个头都用 setdefault:上游显式给了头时不覆盖。
    """

    async def _hook(request: httpx.Request) -> None:
        await inject_request_headers(request)
        account_id = current_context().get("account_id")
        if account_id:
            request.headers.setdefault(ACCOUNT_HEADER, str(account_id))
        if internal_secret:
            request.headers.setdefault(SECRET_HEADER, internal_secret)

    return _hook


class GatewayClient:
    """llm-gateway HTTP 客户端:任何失败统一映射 UpstreamError(502)。"""

    def __init__(
        self,
        base_url: str,
        timeout_seconds: float = 60.0,
        model: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        retry_attempts: int = 2,
        retry_backoff_seconds: float = 1.5,
        internal_secret: str = "",
    ) -> None:
        self.model = model  # None:走网关默认路由
        self.retry_attempts = max(0, retry_attempts)
        self.retry_backoff_seconds = max(0.0, retry_backoff_seconds)
        # 网关 BYOK:账号头 + 内部密钥头(密钥留空时只带账号,走平台默认密钥)
        self.internal_secret = internal_secret
        self._client = httpx.AsyncClient(
            base_url=base_url,
            timeout=timeout_seconds,
            transport=transport,
            event_hooks={"request": [_identity_headers_hook(internal_secret)]},
        )

    async def _backoff(
        self, log: Any, attempt: int, code: str, status: int | None
    ) -> None:
        """记录一次重试并按指数退避(1.5s、3s、6s…)。"""
        log.warning(
            "llm_retry",
            attempt=attempt + 1,
            max_attempts=self.retry_attempts,
            code=code,
            status=status,
        )
        await asyncio.sleep(self.retry_backoff_seconds * (2**attempt))

    def _chosen_model(self, model: str | None) -> str | None:
        """取模型:调用参数 > 调用链绑定(P1-G §6.1)> 构造配置(LLM_MODEL)。

        绑定优先于构造配置:run/会话级选择必须能覆盖部署时的 LLM_MODEL,
        否则 dev(.env 里已填 LLM_MODEL)就永远选不到别的模型;只有调用链
        没绑定(P1-G 之外的调用方)时才回落到构造配置。
        """
        return model or current_model() or self.model

    @staticmethod
    def _payload(
        messages: list[dict[str, Any]],
        *,
        chosen: str | None,
        tools: list[dict[str, Any]] | None,
        response_format: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """请求体:模型为空时不带 model 键(交网关默认路由)。"""
        payload: dict[str, Any] = {"messages": messages}
        if chosen:
            payload["model"] = chosen
        if tools:
            payload["tools"] = tools
        if response_format is not None:
            payload["response_format"] = response_format
        return payload

    async def complete(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> LLMReply:
        chosen = self._chosen_model(model)
        log = get_logger("agent_orchestrator.llm")
        payload = self._payload(
            messages, chosen=chosen, tools=tools, response_format=response_format
        )
        attempt = 0
        while True:
            call_started = time.perf_counter()
            try:
                resp = await self._client.post("/v1/completions", json=payload)
            except httpx.TransportError as exc:
                # 连接/超时类错误可重试;最终失败统一映射 502
                if attempt >= self.retry_attempts:
                    raise _upstream_error(
                        "llm.upstream_error", f"模型网关不可达:{exc}"
                    ) from exc
                await self._backoff(log, attempt, "llm.upstream_error", None)
                attempt += 1
                continue
            if resp.status_code != 200:
                detail = _error_detail(resp)
                if (
                    resp.status_code in _RETRYABLE_STATUSES
                    and attempt < self.retry_attempts
                ):
                    await self._backoff(log, attempt, detail["code"], resp.status_code)
                    attempt += 1
                    continue
                raise _upstream_error(
                    detail["code"],
                    detail["message"],
                    status=resp.status_code,
                )
            break
        latency_ms = round((time.perf_counter() - call_started) * 1000)
        data = resp.json()
        # P1-G §6.2:网关发生模型回退时把跳数交给观察者(run 落事件/对话记日志)
        await notify_fallbacks(data.get("fallbacks"))
        calls = _parse_tool_calls(data.get("tool_calls"))
        # P0-1 用量闭环:网关回传的 usage 记进当前采集器(无采集器时 no-op)
        usage_service.record(
            _parse_usage(
                data.get("usage"),
                data.get("model") or chosen,
                latency_ms=latency_ms,
                stream=False,
            )
        )
        log.info(
            "llm_call",
            model=chosen,
            prompt_chars=sum(len(str(m.get("content") or "")) for m in messages),
            tool_calls=len(calls),
            retries=attempt,
        )
        return LLMReply(content=data.get("content") or "", tool_calls=calls)

    async def stream_events(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> AsyncIterator[LLMStreamEvent]:
        """流式调用:逐段产出正文增量,收尾片里的工具调用单独成一个事件。

        网关契约(POST /v1/completions/stream):正文帧 {"delta": "..."};
        收尾帧 {"done": true, "content": "<全文>", "tool_calls": [...]}(无工具时
        省略该键),工具调用**只在** done 片出现,所以工具轮可以边收正文边执行。

        流一旦开始就无法改状态码,所以失败分两处:开流前(非 200)直接抛;
        流中途(error 片 / 连接断)在产出若干增量后抛——调用方自行决定
        已产出的部分怎么处理(对话侧会把它落库,不丢半截回复)。

        重试只在"开流前":一旦已经吐出增量,重发会拼出重复正文,故绝不重试。
        """
        chosen = self._chosen_model(model)
        log = get_logger("agent_orchestrator.llm")
        payload = self._payload(
            messages, chosen=chosen, tools=tools, response_format=response_format
        )
        chunks: list[str] = []
        calls: tuple[ToolCall, ...] = ()
        raw_usage: Any = None
        usage_model: str | None = None
        attempt = 0
        attempt_started = time.perf_counter()
        attempt_ended = attempt_started
        first_token_at: float | None = None
        last_token_at: float | None = None
        while True:
            started = False  # 本轮是否已吐出增量
            retry_after: tuple[str, int | None] | None = None
            raw_usage = None
            usage_model = None
            attempt_started = time.perf_counter()
            first_token_at = None
            last_token_at = None
            try:
                async with self._client.stream(
                    "POST", "/v1/completions/stream", json=payload
                ) as resp:
                    if resp.status_code != 200:
                        await resp.aread()
                        detail = _error_detail(resp)
                        if (
                            resp.status_code in _RETRYABLE_STATUSES
                            and attempt < self.retry_attempts
                        ):
                            retry_after = (detail["code"], resp.status_code)
                        else:
                            raise _upstream_error(
                                detail["code"],
                                detail["message"],
                                status=resp.status_code,
                            )
                    else:
                        async for line in resp.aiter_lines():
                            if not line.startswith("data: "):
                                continue
                            try:
                                data = json.loads(line[6:])
                            except ValueError:
                                continue
                            error = data.get("error")
                            if error:
                                raise _upstream_error(
                                    str(error.get("code") or "llm.upstream_error"),
                                    str(error.get("message") or "模型流式调用失败"),
                                )
                            if data.get("done"):
                                # done 片:usage/tool_calls/fallbacks 都只在这里出现一次
                                await notify_fallbacks(data.get("fallbacks"))
                                if data.get("usage"):
                                    raw_usage = data.get("usage")
                                    usage_model = data.get("model") or chosen
                                calls = _parse_tool_calls(data.get("tool_calls"))
                            progress = _parse_tool_progress(data.get("tool_progress"))
                            if progress is not None:
                                # 参数还在生成:只用于展示,不算"已吐出正文"
                                yield LLMStreamEvent(tool_progress=progress)
                            delta = data.get("delta")
                            if isinstance(delta, str) and delta:
                                now = time.perf_counter()
                                if first_token_at is None:
                                    first_token_at = now
                                last_token_at = now
                                started = True
                                chunks.append(delta)
                                yield LLMStreamEvent(text=delta)
                            # 推理增量:不算正文,单独事件交给调用方展示
                            reasoning = data.get("reasoning")
                            if isinstance(reasoning, str) and reasoning:
                                now = time.perf_counter()
                                if first_token_at is None:
                                    first_token_at = now
                                last_token_at = now
                                yield LLMStreamEvent(reasoning=reasoning)
            except httpx.TransportError as exc:
                if started or attempt >= self.retry_attempts:
                    raise _upstream_error(
                        "llm.upstream_error", f"模型网关不可达:{exc}"
                    ) from exc
                retry_after = ("llm.upstream_error", None)
            if retry_after is None:
                attempt_ended = time.perf_counter()
                break
            await self._backoff(log, attempt, *retry_after)
            attempt += 1
        usage_sample = _parse_usage(
            raw_usage,
            usage_model,
            ttft_ms=(
                round((first_token_at - attempt_started) * 1000)
                if first_token_at is not None
                else None
            ),
            latency_ms=round((attempt_ended - attempt_started) * 1000),
            generation_ms=(
                round((last_token_at - first_token_at) * 1000)
                if first_token_at is not None and last_token_at is not None
                else None
            ),
            stream=True,
        )
        usage_service.record(usage_sample)
        log.info(
            "llm_stream",
            model=chosen,
            prompt_chars=sum(len(str(m.get("content") or "")) for m in messages),
            chars=len("".join(chunks)),
            tool_calls=len(calls),
            retries=attempt,
        )
        if calls:
            # 工具调用在所有正文增量之后才下发:调用方据此决定"这一轮是工具轮"
            yield LLMStreamEvent(tool_calls=calls)

    async def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> AsyncIterator[str]:
        """流式调用(只要正文):stream_events 的薄包装,现有调用方零改动。"""
        async for event in self.stream_events(
            messages, model=model, tools=tools, response_format=response_format
        ):
            if event.text:
                yield event.text

    async def list_models(self) -> list[dict[str, Any]] | None:
        """网关可用模型(P1-G):失败/不可达/形状不对返回 None(调用方回退配置)。

        llm-gateway GET /v1/models 的形状是
        {"default_model": ..., "data": [{"id", "owned_by", ...}]};这里只投影
        路由需要的两列,不把网关的 DTO 泄漏到 API 层。
        """
        try:
            resp = await self._client.get("/v1/models")
            if resp.status_code != 200:
                return None
            data = resp.json()
        except (httpx.HTTPError, ValueError):
            return None
        raw = data.get("data") if isinstance(data, dict) else data
        if not isinstance(raw, list):
            return None
        models: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            model_id = item.get("id")
            if not model_id:
                continue
            option: dict[str, Any] = {
                "id": str(model_id),
                "owned_by": str(item.get("owned_by") or "beauty-moon"),
            }
            context_window = item.get("context_window")
            if (
                isinstance(context_window, int)
                and not isinstance(context_window, bool)
                and context_window > 0
            ):
                option["context_window"] = context_window
            models.append(option)
        return models

    async def aclose(self) -> None:
        await self._client.aclose()
