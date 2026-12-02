"""HTTP 观测装配(docs/operations/observability.md P0)。

- `RequestContextMiddleware`:纯 ASGI 中间件(不用 BaseHTTPMiddleware,
  避免它把 SSE 的 body 流缓冲起来)。职责:解析/生成 request_id、
  解析 traceparent、绑定日志上下文、回写 X-Request-ID、打访问日志、
  记录 SSE 建连/关闭、未捕获异常带栈打一条、
  请求结束后清理 contextvars。
- `install_app_error_handler`:统一 AppError → JSON 响应,并按 4xx/5xx
  打一条 error_code 日志(5xx 带栈)。替换各服务同构的 handler。
- `inject_request_headers`:httpx 出站事件钩子,把 request_id/traceparent
  透传给下游服务。
- 每个响应结束前顺手记 RED 指标(common.metrics,见 §9),业务指标由各服务自报。
"""

from __future__ import annotations

import asyncio
import contextvars
import re
import time
import uuid
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from common import metrics, tracing
from common.config import BaseAppSettings
from common.errors import AppError
from common.logging import bind_request_context, clear_request_context, get_logger
from common.metrics import METRICS_PATH

REQUEST_ID_HEADER = "x-request-id"
TRACEPARENT_HEADER = "traceparent"
SSE_MEDIA_TYPE = "text/event-stream"

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
_TRACEPARENT_RE = re.compile(
    r"^(?P<version>[0-9a-f]{2})-(?P<trace_id>[0-9a-f]{32})-"
    r"(?P<span_id>[0-9a-f]{16})-(?P<flags>[0-9a-f]{2})$"
)
_PROBE_PATHS = frozenset({"/healthz", "/readyz", METRICS_PATH})
_ALERT_STATUSES = frozenset({401, 403, 409, 429})
# 出站透传用:当前请求的 traceparent 原文(不进日志上下文,避免噪声)。
_traceparent_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "traceparent", default=None
)


def current_traceparent() -> str | None:
    """出站透传用的 traceparent:优先当前 OTel span,其次入站头原文。"""
    return tracing.current_traceparent() or _traceparent_var.get()


def _request_id_from(headers: Headers) -> str | None:
    candidate = (headers.get(REQUEST_ID_HEADER) or "").strip()
    if candidate and _REQUEST_ID_RE.match(candidate):
        return candidate
    return None


def _trace_id_from(traceparent: str | None) -> str | None:
    if not traceparent:
        return None
    match = _TRACEPARENT_RE.match(traceparent.strip().lower())
    return match.group("trace_id") if match else None


#: 资源 id 段:32 位 hex(uuid4().hex,见 packages/database/database/base.py)、
#: 标准 UUID、纯数字。只认高熵/纯数字形态,避免把 `stream`、`v1` 这类静态段误伤。
_ID_SEGMENT_PATTERNS = (
    re.compile(r"^[0-9a-f]{32}$"),
    re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"),
    re.compile(r"^\d+$"),
)


def normalize_path_template(path: str) -> str:
    """把路径里的资源 id 段换成 `{id}`,得到低基数路由模板。

    网关的 catch-all 路由(`/api/{path:path}`)会让日志/指标的 route 维度坍缩,
    代理层用本函数把真实路径归一化后写进 `request.state.route_template`,
    中间件再从那里取模板(见 `_route_template`)。不能直接用原始 path:
    run_id / conversation_id 会把指标基数打爆。
    """
    if not path.startswith("/"):
        path = "/" + path
    segments = []
    for segment in path.split("/"):
        lowered = segment.lower()
        if segment and any(pattern.match(lowered) for pattern in _ID_SEGMENT_PATTERNS):
            segments.append("{id}")
        else:
            segments.append(segment)
    return "/".join(segments)


def _state_value(scope: Scope, key: str) -> str | None:
    """读应用层写进 `request.state` 的低基数标签。

    `scope["state"]` 是 Starlette `request.state` 背后的同一个 dict,所以即使
    路由处理跑在 BaseHTTPMiddleware 的独立 anyio 任务里(contextvars 不回传),
    这里也能读到。当前用于代理网关的 `route_template` 与 `upstream`。
    """
    state = scope.get("state")
    if isinstance(state, dict):
        value = state.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _route_template(scope: Scope) -> str:
    # 应用层解析出真实模板时优先用它(网关代理的路由不是 FastAPI 路由)。
    template = _state_value(scope, "route_template")
    if template is not None:
        return template
    route = scope.get("route")
    path = getattr(route, "path", None)
    if isinstance(path, str) and path:
        return path
    return "unmatched"


class _ResponseState:
    """一次请求内 send 包装需要记住的状态。"""

    __slots__ = (
        "status",
        "route",
        "upstream",
        "started",
        "is_sse",
        "frames",
        "completed",
        "sse_logged",
    )

    def __init__(self) -> None:
        self.status = 0
        self.route = ""
        self.upstream = ""
        self.started = 0.0
        self.is_sse = False
        self.frames = 0
        self.completed = False
        self.sse_logged = False


class RequestContextMiddleware:
    """请求上下文与访问日志中间件。"""

    def __init__(self, app: ASGIApp, settings: BaseAppSettings) -> None:
        self.app = app
        self.settings = settings
        self.log = get_logger("http")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        request_id = _request_id_from(headers) or uuid.uuid4().hex
        traceparent = headers.get(TRACEPARENT_HEADER)
        trace_id = _trace_id_from(traceparent)
        method = scope.get("method", "")
        path = scope.get("path", "")
        began = time.perf_counter()

        # 追踪:OTel 插桩在更外层建了服务端 span 就用它的 trace_id/span_id
        # (日志 ↔ 追踪 ↔ 下游同一条链路);没有 span 时退回入站 traceparent。
        span_context = tracing.current_span_context()
        if span_context is not None:
            trace_id = f"{span_context.trace_id:032x}"
            span_id = f"{span_context.span_id:016x}"
            traceparent = tracing.format_traceparent(span_context)
            bind_request_context(
                request_id=request_id,
                method=method,
                path=path,
                trace_id=trace_id,
                span_id=span_id,
            )
        else:
            bind_request_context(request_id=request_id, method=method, path=path)
            if trace_id:
                bind_request_context(trace_id=trace_id)
        token = _traceparent_var.set(traceparent)
        state = _ResponseState()
        try:

            async def send_wrapper(message: Message) -> None:
                if message["type"] == "http.response.start":
                    await self._on_response_start(
                        message, scope, state, request_id, began
                    )
                elif message["type"] == "http.response.body" and state.is_sse:
                    state.frames += (message.get("body") or b"").count(b"\n\n")
                    if not message.get("more_body", False):
                        state.completed = True
                await send(message)

            await self.app(scope, receive, send_wrapper)
        except asyncio.CancelledError:
            # 客户端断开(SSE 常见):不算错误,交给 finally 记 sse_closed。
            raise
        except Exception as exc:  # noqa: BLE001 - 记录后原样抛出
            route = state.route or _route_template(scope)
            self.log.exception(
                "unhandled_exception",
                status=state.status or 500,
                route=route,
                exc_type=type(exc).__name__,
            )
            # 响应还没开始 => 外层 ServerErrorMiddleware 会兜底 500,
            # 这里补一条访问日志,保证"每请求一行"不缺口。
            if not state.started:
                duration = time.perf_counter() - began
                self._observe(scope, route, 500, duration)
                self._log_access(
                    500,
                    route,
                    scope.get("path", ""),
                    _ms(duration),
                    scope.get("method", ""),
                    upstream=state.upstream or _state_value(scope, "upstream"),
                )
            raise
        finally:
            self._on_request_end(state, began)
            _traceparent_var.reset(token)
            clear_request_context()

    async def _on_response_start(
        self,
        message: Message,
        scope: Scope,
        state: _ResponseState,
        request_id: str,
        began: float,
    ) -> None:
        state.status = int(message["status"])
        state.started = time.perf_counter()
        state.route = _route_template(scope)
        state.upstream = _state_value(scope, "upstream") or ""
        headers = Headers(raw=message.get("headers", []))
        state.is_sse = SSE_MEDIA_TYPE in (headers.get("content-type") or "")
        # 回写 request id:先摘掉应用自己写的同名头,避免重复。
        raw = [
            (key, value)
            for key, value in message.get("headers", [])
            if key.lower() != REQUEST_ID_HEADER.encode()
        ]
        raw.append((REQUEST_ID_HEADER.encode(), request_id.encode()))
        message["headers"] = raw
        if state.route != "unmatched":
            bind_request_context(route=state.route)
        duration = state.started - began
        self._observe(scope, state.route, state.status, duration)
        if state.is_sse:
            self.log.info(
                "sse_opened",
                route=state.route,
                upstream=state.upstream or None,
                status=state.status,
                duration_ms=_ms(duration),
            )
            return
        self._log_access(
            state.status,
            state.route,
            scope.get("path", ""),
            _ms(duration),
            scope.get("method", ""),
            upstream=state.upstream or None,
        )
        duration_ms = _ms(duration)
        if (
            duration_ms >= self.settings.slow_request_ms
            and self.settings.access_log_enabled
        ):
            self.log.warning(
                "http_request_slow",
                route=state.route,
                upstream=state.upstream or None,
                status=state.status,
                duration_ms=duration_ms,
                threshold_ms=self.settings.slow_request_ms,
            )

    def _observe(self, scope: Scope, route: str, status: int, duration: float) -> None:
        metrics.observe_http(
            service=self.settings.service_name,
            method=scope.get("method", ""),
            route=route,
            status=status,
            duration_seconds=duration,
        )

    def _log_access(
        self,
        status: int,
        route: str,
        path: str,
        duration_ms: float,
        method: str = "",
        upstream: str | None = None,
    ) -> None:
        if not self.settings.access_log_enabled:
            return
        fields: dict[str, Any] = {
            "route": route,
            "status": status,
            "duration_ms": duration_ms,
        }
        if upstream:
            fields["upstream"] = upstream
        if route == "unmatched":
            fields["path"] = path
        if status >= 500:
            self.log.error("http_request", **fields)
        elif path in _PROBE_PATHS:
            self.log.debug("http_request", **fields)
        elif status in _ALERT_STATUSES:
            self.log.warning("http_request", **fields)
        else:
            self.log.info("http_request", **fields)

    def _on_request_end(self, state: _ResponseState, began: float) -> None:
        if state.is_sse and not state.sse_logged:
            state.sse_logged = True
            self.log.info(
                "sse_closed",
                route=state.route,
                upstream=state.upstream or None,
                status=state.status,
                duration_ms=_ms(time.perf_counter() - began),
                frames=state.frames,
                disconnected=not state.completed,
            )


def _ms(seconds: float) -> float:
    return round(seconds * 1000, 1)


def install_app_error_handler(app: FastAPI) -> None:
    """把 AppError 统一渲染成 JSON,并记录 error_code 日志。"""
    log = get_logger("http")

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        bind_request_context(error_code=exc.code)
        if exc.status >= 500:
            log.error(
                "app_error",
                error_code=exc.code,
                status=exc.status,
                exc_info=exc,
            )
        else:
            log.warning("app_error", error_code=exc.code, status=exc.status)
        return JSONResponse(status_code=exc.status, content=exc.to_dict())


async def inject_request_headers(request: httpx.Request) -> None:
    """httpx 出站钩子:透传 request_id 与 traceparent(下游沿用同一条链路)。"""
    from common.logging import current_context

    request_id = current_context().get("request_id")
    if request_id:
        request.headers.setdefault(REQUEST_ID_HEADER, str(request_id))
    traceparent = current_traceparent()
    if traceparent:
        request.headers.setdefault(TRACEPARENT_HEADER, traceparent)
