"""博客公开只读代理:GET/HEAD /api/blog/* → blog-service /v1/blog/*。

博客前端(apps/blog)在 Vercel 上以 SSR/ISR 访问这里,因此这条路由
**不要求会话与 CSRF**,也不接受任何写方法:

- 只放行 posts/tags/series/topics/archive/media/preview 与 feed.xml;
- admin 及其它路径一律 404(不泄漏博客服务的管理面);
- 只转发 GET/HEAD,其余方法 405(带 Allow 头);
- ETag/Last-Modified/Cache-Control 原样回传,保留 304 语义;
- 必须在通用 /api/{path} 代理之前注册(见 main.create_app)。

限流走独立的 blog 限流桶(默认 600/min/IP,见 main._rate_limit)。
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
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from starlette.responses import Response

from api_gateway.api.blog_routes import blog_route_template
from api_gateway.api.deps import get_client, get_settings, require_blog_login
from api_gateway.api.proxy import Upstream, _base, _record_proxy
from api_gateway.core.config import Settings

router = APIRouter()

#: 允许匿名读取的一级路径;feed.xml 是单个文件而不是集合。
#: preview 的鉴权在签名 token 上(blog-service 校验),media 只暴露已上传的不可变对象。
_PUBLIC_ROOTS = frozenset(
    {"posts", "tags", "series", "topics", "archive", "media", "preview"}
)
_PUBLIC_EXACT = frozenset({"feed.xml"})
_FORWARD_HEADERS = ("accept", "if-none-match", "if-modified-since")
_PASSTHROUGH_HEADERS = ("etag", "cache-control", "last-modified")
_METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]


def _segments(path: str) -> list[str] | None:
    """拆分并校验路径段;空段/点段/反斜杠一律视为非法(防目录穿越)。"""
    parts = [part for part in path.strip("/").split("/")]
    for part in parts:
        if not part or part in {".", ".."} or "\\" in part:
            return None
    return parts


def resolve_blog_upstream(settings: Settings, path: str) -> Upstream | None:
    """把 /api/blog/<path> 解析成 blog-service 的公开读地址;非法路径返回 None。"""
    if path.strip("/") in _PUBLIC_EXACT:
        return Upstream("blog", _base(settings.blog_base_url) + "/v1/blog/feed.xml")
    parts = _segments(path)
    if parts is None:
        return None
    root = parts[0]
    # 管理面在 /v1/blog/admin/*,公开路由连段名都不允许出现
    if root not in _PUBLIC_ROOTS or "admin" in parts:
        return None
    # 段名可能含中文(标签/系列名),按 RFC 3986 逐段编码后再拼上游 URL
    encoded = "/".join(quote(part, safe="") for part in parts)
    return Upstream("blog", _base(settings.blog_base_url) + "/v1/blog/" + encoded)


def _headers(request: Request) -> dict[str, str]:
    headers: dict[str, str] = {}
    for name in _FORWARD_HEADERS:
        value = request.headers.get(name)
        if value:
            headers[name] = value
    context = current_context()
    request_id = context.get("request_id")
    if request_id:
        headers[REQUEST_ID_HEADER] = str(request_id)
    traceparent = current_traceparent()
    if traceparent:
        headers[TRACEPARENT_HEADER] = str(traceparent)
    return headers


@router.api_route("/api/blog/{path:path}", methods=_METHODS)
async def blog_public(
    path: str,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    client: Annotated[httpx.AsyncClient, Depends(get_client)],
) -> Response:
    if request.method not in {"GET", "HEAD"}:
        return JSONResponse(
            status_code=405,
            headers={"Allow": "GET, HEAD"},
            content={
                "code": "api_gateway.method_not_allowed",
                "message": "博客接口只支持只读访问",
                "details": {"method": request.method},
            },
        )
    upstream = resolve_blog_upstream(settings, path)
    if upstream is None:
        raise NotFoundError("api_gateway.route_not_found", "API 网关未配置该路由")
    # 预览链接是 bearer token,额外要求博客登录会话,避免只凭 URL 读取未发布内容。
    if path.strip("/").split("/", 1)[0] == "preview":
        require_blog_login(request)
    route = blog_route_template(path, private=False)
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
            headers=_headers(request),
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
    passthrough = {
        header: value
        for header in _PASSTHROUGH_HEADERS
        if (value := proxied.headers.get(header))
    }
    return Response(
        content=proxied.content,
        status_code=proxied.status_code,
        media_type=proxied.headers.get("content-type"),
        headers=passthrough,
    )
