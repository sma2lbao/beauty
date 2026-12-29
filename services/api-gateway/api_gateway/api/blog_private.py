"""博客登录后只读代理:/api/blog/private/*。

公开面 /api/blog/* 永远只返回 public 内容;本路由先校验浏览器会话,
再用内部密钥 + X-Account-Id 调 blog-service 的私有读 API。响应禁止共享缓存。
"""

from __future__ import annotations

import time
from typing import Annotated
from urllib.parse import quote

import httpx
from common import tracing
from common.errors import NotFoundError, UpstreamError
from common.logging import bind_request_context, current_context
from common.middleware import (
    REQUEST_ID_HEADER,
    TRACEPARENT_HEADER,
    current_traceparent,
)
from common.security import SECRET_HEADER
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from starlette.responses import Response

from api_gateway.api.blog_routes import blog_route_template
from api_gateway.api.deps import get_client, get_settings, require_blog_login
from api_gateway.api.proxy import Upstream, _base, _record_proxy
from api_gateway.core.config import Settings

router = APIRouter()

_PRIVATE_ROOTS = frozenset({"posts", "tags", "series", "topics", "archive", "media"})
_PRIVATE_EXACT = frozenset({"feed.xml"})
_FORWARD_HEADERS = ("accept", "if-none-match", "if-modified-since")
_METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]


def _segments(path: str) -> list[str] | None:
    parts = path.strip("/").split("/")
    for part in parts:
        if not part or part in {".", ".."} or "\\" in part:
            return None
    return parts


def resolve_blog_private_upstream(settings: Settings, path: str) -> Upstream | None:
    if path.strip("/") in _PRIVATE_EXACT:
        return Upstream(
            "blog", _base(settings.blog_base_url) + "/v1/blog/private/feed.xml"
        )
    parts = _segments(path)
    if parts is None:
        return None
    if parts[0] not in _PRIVATE_ROOTS or "admin" in parts or "private" in parts:
        return None
    encoded = "/".join(quote(part, safe="") for part in parts)
    return Upstream(
        "blog", _base(settings.blog_base_url) + "/v1/blog/private/" + encoded
    )


def _headers(request: Request, settings: Settings, state: dict) -> dict[str, str]:
    headers: dict[str, str] = {}
    for name in _FORWARD_HEADERS:
        value = request.headers.get(name)
        if value:
            headers[name] = value
    if not settings.blog_internal_secret:
        raise UpstreamError(
            "api_gateway.blog_private_unavailable",
            "博客私有接口未配置内部访问凭证",
        )
    headers[SECRET_HEADER] = settings.blog_internal_secret
    account_id = (state.get("user") or {}).get("account_id")
    if not account_id:
        raise UpstreamError(
            "api_gateway.blog_private_unavailable", "登录会话缺少账号信息"
        )
    headers["X-Account-Id"] = str(account_id)
    context = current_context()
    request_id = context.get("request_id")
    if request_id:
        headers[REQUEST_ID_HEADER] = str(request_id)
    traceparent = current_traceparent()
    if traceparent:
        headers[TRACEPARENT_HEADER] = str(traceparent)
    return headers


@router.api_route("/api/blog/private/{path:path}", methods=_METHODS)
async def blog_private(
    path: str,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    client: Annotated[httpx.AsyncClient, Depends(get_client)],
    state: Annotated[dict, Depends(require_blog_login)],
) -> Response:
    if request.method not in {"GET", "HEAD"}:
        return JSONResponse(
            status_code=405,
            headers={"Allow": "GET, HEAD"},
            content={
                "code": "api_gateway.method_not_allowed",
                "message": "博客私有接口只支持只读访问",
                "details": {"method": request.method},
            },
        )
    upstream = resolve_blog_private_upstream(settings, path)
    if upstream is None:
        raise NotFoundError("api_gateway.route_not_found", "API 网关未配置该路由")
    route = blog_route_template(path, private=True)
    request.state.route_template = route
    request.state.upstream = upstream.service
    bind_request_context(upstream=upstream.service)
    tracing.update_current_span(
        f"{request.method} {route}",
        {"http.route": route, "upstream": upstream.service},
    )
    began = time.perf_counter()
    try:
        proxied = await client.request(
            request.method,
            upstream.url,
            params=request.query_params,
            headers=_headers(request, settings, state),
        )
    except httpx.HTTPError as exc:
        raise UpstreamError(
            "api_gateway.blog_unreachable", "博客服务不可达,请稍后再试"
        ) from exc
    _record_proxy(
        settings,
        upstream=upstream.service,
        route=route,
        method=request.method,
        status=proxied.status_code,
        began=began,
        stream=False,
    )
    headers = {"Cache-Control": "private, no-store", "X-Robots-Tag": "noindex"}
    if content_type := proxied.headers.get("content-type"):
        headers["Content-Type"] = content_type
    return Response(
        content=proxied.content,
        status_code=proxied.status_code,
        headers=headers,
    )
