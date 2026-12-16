"""MCP 透明代理：协议与鉴权都在 mcp-service，网关只做转发。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from api_gateway.core.config import Settings

router = APIRouter(tags=["mcp-proxy"])

_FORWARD_REQUEST_HEADERS = (
    "authorization",
    "x-api-key",
    "accept",
    "content-type",
    "mcp-protocol-version",
    "mcp-session-id",
    "last-event-id",
)
_FORWARD_RESPONSE_HEADERS = (
    "content-type",
    "www-authenticate",
    "mcp-protocol-version",
    "mcp-session-id",
    "cache-control",
    "retry-after",
)


def _base(url: str) -> str:
    return url.rstrip("/")


def _request_headers(request: Request) -> dict[str, str]:
    headers = {
        name: value
        for name in _FORWARD_REQUEST_HEADERS
        if (value := request.headers.get(name)) is not None
    }
    return headers


async def _forward(request: Request, url: str) -> Any:
    client: httpx.AsyncClient = request.app.state.upstream_client
    body = await request.body() if request.method in {"POST", "PUT", "PATCH"} else None
    headers = _request_headers(request)
    try:
        upstream = await client.send(
            client.build_request(
                request.method,
                url,
                params=request.query_params,
                content=body,
                headers=headers,
                timeout=httpx.Timeout(60.0, connect=5.0, read=None),
            ),
            stream=True,
        )
    except httpx.HTTPError:
        return JSONResponse(
            status_code=502,
            content={
                "code": "mcp.upstream_unavailable",
                "message": "MCP 接入服务暂时不可用",
                "details": {},
            },
        )
    response_headers = {
        name: value
        for name in _FORWARD_RESPONSE_HEADERS
        if (value := upstream.headers.get(name)) is not None
    }
    content_type = upstream.headers.get("content-type", "")
    if "text/event-stream" not in content_type or upstream.is_stream_consumed:
        content = (
            upstream.content if upstream.is_stream_consumed else await upstream.aread()
        )
        await upstream.aclose()
        return Response(
            content=content,
            status_code=upstream.status_code,
            headers=response_headers,
        )

    async def chunks() -> AsyncIterator[bytes]:
        async for chunk in upstream.aiter_raw():
            yield chunk

    return StreamingResponse(
        chunks(),
        status_code=upstream.status_code,
        headers=response_headers,
        background=BackgroundTask(upstream.aclose),
    )


@router.api_route(
    "/api/mcp/{provider:path}",
    methods=["GET", "POST", "DELETE", "HEAD", "OPTIONS"],
    include_in_schema=False,
)
async def mcp_proxy(request: Request, provider: str) -> Any:
    settings: Settings = request.app.state.settings
    return await _forward(
        request, _base(settings.mcp_service_base_url) + "/mcp/" + provider
    )


@router.api_route(
    "/.well-known/oauth-protected-resource/api/mcp/{provider:path}",
    methods=["GET", "HEAD", "OPTIONS"],
    include_in_schema=False,
)
async def mcp_resource_metadata(request: Request, provider: str) -> Any:
    settings: Settings = request.app.state.settings
    return await _forward(
        request,
        _base(settings.mcp_service_base_url)
        + "/.well-known/oauth-protected-resource/api/mcp/"
        + provider,
    )


@router.api_route(
    "/.well-known/oauth-authorization-server",
    methods=["GET", "HEAD", "OPTIONS"],
    include_in_schema=False,
)
async def oauth_authorization_server_metadata(request: Request) -> Any:
    settings: Settings = request.app.state.settings
    return await _forward(
        request,
        _base(settings.account_base_url) + "/.well-known/oauth-authorization-server",
    )
