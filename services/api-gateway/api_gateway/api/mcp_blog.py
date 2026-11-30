"""公开博客 MCP 端点:POST/GET/DELETE /api/mcp/blog(Streamable HTTP JSON-RPC)。

与 agent-orchestrator 的 /mcp 保持同一套传输契约:

- `MCP-Protocol-Version` 头分流双栈,未知版本是 HTTP 400 JSON-RPC -32600;
- 先鉴权(API Key / OAuth token)再解析 body,401 带 WWW-Authenticate;
- 非法 JSON -32700、非对象 -32600、无 id 的通知 202;
- Accept 含 text/event-stream 时回单帧 SSE,否则普通 JSON;
- DELETE 无状态栈 204、旧栈 405;GET 固定 405(本实现不做长连接)。

单独拆出文件而不是并进 blog_public:后者是匿名只读代理,这里是需要凭证的
JSON-RPC 面,两者的鉴权/方法约束完全不同。
"""

from __future__ import annotations

import json
from typing import Annotated, Any
from urllib.parse import urlsplit, urlunsplit

from common.errors import AppError, UnauthorizedError
from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from api_gateway.api.deps import get_client, get_settings
from api_gateway.core.config import Settings
from api_gateway.services.blog_mcp import (
    MAX_PAYLOAD_BYTES,
    PROTOCOL_VERSION_LEGACY,
    PROTOCOL_VERSION_STATELESS,
    SUPPORTED_PROTOCOL_VERSIONS,
    BlogClient,
    MCPPrincipal,
    authenticate,
    handle_jsonrpc,
)

router = APIRouter(tags=["blog-mcp"])

PROTOCOL_HEADER = "MCP-Protocol-Version"


def _resolve_version(raw: str | None) -> str | None:
    """请求头 → 协议栈版本;缺失落 legacy,不支持的版本返回 None。"""
    if raw is None or not raw.strip():
        return PROTOCOL_VERSION_LEGACY
    version = raw.strip()
    return version if version in SUPPORTED_PROTOCOL_VERSIONS else None


def _version_headers(version: str) -> dict[str, str]:
    if version == PROTOCOL_VERSION_STATELESS:
        return {PROTOCOL_HEADER: PROTOCOL_VERSION_STATELESS}
    return {}


def _auth_header(authorization: str | None, x_api_key: str | None) -> str:
    if x_api_key:
        return x_api_key.strip()
    if authorization and authorization.lower().startswith("bearer "):
        return authorization.split(" ", 1)[1].strip()
    raise UnauthorizedError("mcp.auth_missing", "缺少 API Key 或 OAuth token")


def _auth_challenge(settings: Settings) -> str:
    parsed = urlsplit(settings.runtime_public_url)
    metadata = urlunsplit(
        (parsed.scheme, parsed.netloc, "/.well-known/oauth-protected-resource", "", "")
    )
    return f'Bearer resource_metadata="{metadata}"'


def _rpc_error(
    request_id: Any, code: int, message: str, *, data: dict[str, Any] | None = None
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def _unauthorized(settings: Settings, version: str) -> JSONResponse:
    return JSONResponse(
        {"error": "unauthorized", "error_description": "认证失败"},
        status_code=401,
        headers={
            "WWW-Authenticate": _auth_challenge(settings),
            **_version_headers(version),
        },
    )


async def _principal(request: Request, key: str) -> MCPPrincipal:
    settings = get_settings(request)
    return await authenticate(get_client(request), settings, key)


@router.get("/api/mcp/blog", include_in_schema=False)
async def blog_mcp_get() -> Response:
    """不提供 SSE 长连接(与 orchestrator 一致);显式 405 而不是落到代理。"""
    return Response(status_code=405, headers={"Allow": "POST, DELETE"})


@router.post("/api/mcp/blog")
async def blog_mcp_endpoint(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
) -> Response:
    settings = get_settings(request)
    # 版本分流先于鉴权:未知版本是确定性的协议错误,不必打授权面
    version = _resolve_version(request.headers.get(PROTOCOL_HEADER))
    if version is None:
        return JSONResponse(
            _rpc_error(
                None,
                -32600,
                "不支持的 MCP 协议版本",
                data={"supported_versions": list(SUPPORTED_PROTOCOL_VERSIONS)},
            ),
            status_code=400,
        )
    headers = _version_headers(version)
    try:
        principal = await _principal(request, _auth_header(authorization, x_api_key))
    except AppError:
        return _unauthorized(settings, version)

    raw = await request.body()
    if len(raw) > MAX_PAYLOAD_BYTES:
        return JSONResponse(
            {
                "error": "payload_too_large",
                "error_description": (
                    f"请求体超过 {MAX_PAYLOAD_BYTES // (1024 * 1024)}MB"
                ),
            },
            status_code=413,
            headers=headers,
        )
    try:
        payload = json.loads(raw or b"null")
    except ValueError:
        return JSONResponse(
            _rpc_error(None, -32700, "请求不是合法 JSON"), headers=headers
        )
    if not isinstance(payload, dict):
        return JSONResponse(
            _rpc_error(None, -32600, "请求必须是 JSON-RPC 对象"), headers=headers
        )
    if "id" not in payload:
        return Response(status_code=202, headers=headers)

    request_id = payload.get("id")
    try:
        result = await handle_jsonrpc(
            BlogClient(get_client(request), settings),
            settings,
            principal,
            payload,
            protocol_version=version,
        )
    except AppError as exc:
        code = getattr(exc, "rpc_code", -32000)
        return JSONResponse(
            _rpc_error(request_id, code, exc.message), status_code=200, headers=headers
        )
    body = {"jsonrpc": "2.0", "id": request_id, "result": result}
    if "text/event-stream" in request.headers.get("accept", ""):
        return StreamingResponse(
            iter([f"data: {json.dumps(body, ensure_ascii=False)}\n\n"]),
            media_type="text/event-stream",
            headers=headers,
        )
    return JSONResponse(body, headers=headers)


@router.delete("/api/mcp/blog", include_in_schema=False)
async def blog_mcp_delete(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
) -> Response:
    """无状态栈无会话可删,保留幂等语义(204);旧栈维持 405。"""
    settings = get_settings(request)
    version = _resolve_version(request.headers.get(PROTOCOL_HEADER))
    if version != PROTOCOL_VERSION_STATELESS:
        return Response(status_code=405)
    try:
        await _principal(request, _auth_header(authorization, x_api_key))
    except AppError:
        return _unauthorized(settings, version)
    return Response(status_code=204, headers=_version_headers(version))
