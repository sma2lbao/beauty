"""公开博客 MCP Server:JSON-RPC 方法、工具目录与 account-service 鉴权。

传输与公开 MCP 契约对齐 agent-orchestrator(见 docs/design/mcp-dual-stack.md):

- 双栈:`2026-07-28` 无状态自包含 + `2025-03-26` legacy;版本由 HTTP 层
  按 `MCP-Protocol-Version` 头分流,本模块只负责方法分派;
- 认证仍由 account-service 完成:API Key(`bm_live_` 前缀)走
  `POST /v1/api-keys/verify`,其余按 OAuth 2.1 access token 内省
  `POST /v1/oauth/introspect`;
- scope:`mcp:tools:read` / `mcp:tools:call` / `artifacts:read`;
- 写/管理工具要求账号角色为 `admin`(由 account-service 按 `users.role`
  与 `ADMIN_EMAILS` 判定);非管理员只能读,真正的写权限边界仍在
  blog-service 管理 API 的内部密钥。

工具统一以 `mcp__blog__` 前缀暴露,读工具走 blog-service 公开 API(只返回已发布),
写工具走管理 API 并透传账号与 API Key id,便于审计。
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx
from common.errors import (
    AppError,
    NotFoundError,
    PermissionDeniedError,
    UnauthorizedError,
    UpstreamError,
)
from common.security import SECRET_HEADER

from api_gateway.core.config import Settings

#: 有状态会话栈(不带版本头的老客户端也落这里)
PROTOCOL_VERSION_LEGACY = "2025-03-26"
#: 无状态自包含栈(每请求自带版本头,不建会话)
PROTOCOL_VERSION_STATELESS = "2026-07-28"
#: 公告顺序:最新在前(server/discover 与错误响应共用)
SUPPORTED_PROTOCOL_VERSIONS = (PROTOCOL_VERSION_STATELESS, PROTOCOL_VERSION_LEGACY)

SERVER_INFO: dict[str, str] = {"name": "blog", "version": "0.1.0"}
SERVER_CAPABILITIES: dict[str, Any] = {"tools": {}, "resources": {}}
SERVER_INSTRUCTIONS = (
    "博客读写 MCP:读工具对任意有效凭证开放;写/管理工具仅管理员账号可用,"
    "写操作须带 expected_version 乐观锁,发布/下线/归档/删除/恢复均为幂等操作。"
)

TOOL_PREFIX = "mcp__blog__"
READ_SCOPE = "mcp:tools:read"
CALL_SCOPE = "mcp:tools:call"
RESOURCE_SCOPE = "artifacts:read"
RESOURCE_PREFIX = "blog://posts/"
#: 单请求体上限:正文很小,但图片走 Base64(约 +33%)会到数 MB;
#: 8MB 覆盖 blog-service 默认 5MB 图片上限,同时挡住误传大文件。
MAX_PAYLOAD_BYTES = 8 * 1024 * 1024

_SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*$")


class MCPMethodNotFoundError(AppError):
    """本部署不支持的 MCP 方法:JSON-RPC -32601。"""

    def __init__(self, method: str) -> None:
        super().__init__("mcp.method_not_found", f"本部署不支持该方法:{method}")
        self.rpc_code = -32601


class ToolFailure(Exception):
    """工具级失败:转成 tools/call 的 isError 结果,不升级为协议错误。"""


#: account-service 返回的有效角色;未知/缺失一律按普通用户处理(fail closed)
ADMIN_ROLE = "admin"


@dataclass(frozen=True)
class MCPPrincipal:
    account_id: str
    api_key_id: str
    scopes: frozenset[str]
    role: str = "user"

    @property
    def is_admin(self) -> bool:
        return self.role == ADMIN_ROLE


def discover_result() -> dict[str, Any]:
    """server/discover 结果(无状态栈握手探测入口,仅需已认证)。"""
    return {
        "protocolVersions": list(SUPPORTED_PROTOCOL_VERSIONS),
        "protocolVersion": PROTOCOL_VERSION_STATELESS,
        "serverInfo": dict(SERVER_INFO),
        "capabilities": dict(SERVER_CAPABILITIES),
        "instructions": SERVER_INSTRUCTIONS,
    }


def _base(url: str) -> str:
    return url.rstrip("/")


async def authenticate(
    client: httpx.AsyncClient, settings: Settings, key: str
) -> MCPPrincipal:
    """API Key 或 OAuth token → principal;失败一律 401,不泄漏细节。"""
    if not settings.internal_secret:
        raise UnauthorizedError("mcp.auth_unavailable", "公开 MCP 鉴权未配置")
    try:
        if key.startswith("bm_live_"):
            response = await client.post(
                _base(settings.account_base_url) + "/v1/api-keys/verify",
                json={"key": key},
                headers={SECRET_HEADER: settings.internal_secret},
            )
            if response.status_code != 200:
                raise UnauthorizedError("mcp.unauthorized", "API Key 无效或已吊销")
            body = response.json()
            return MCPPrincipal(
                account_id=str(body["account_id"]),
                api_key_id=str(body.get("api_key_id") or ""),
                scopes=frozenset(body.get("scopes") or []),
                role=str(body.get("role") or "user"),
            )
        response = await client.post(
            _base(settings.account_base_url) + "/v1/oauth/introspect",
            json={"token": key},
            headers={SECRET_HEADER: settings.internal_secret},
        )
        body = response.json() if response.status_code == 200 else {}
        if not body.get("active"):
            raise UnauthorizedError("mcp.unauthorized", "OAuth token 无效或已过期")
        return MCPPrincipal(
            account_id=str(body["account_id"]),
            api_key_id=str(body.get("client_id") or "oauth"),
            scopes=frozenset(str(body.get("scope") or "").split()),
            role=str(body.get("role") or "user"),
        )
    except httpx.HTTPError as exc:
        raise UpstreamError("mcp.auth_unavailable", f"鉴权服务不可达:{exc}") from exc


def _require_scope(principal: MCPPrincipal, scope: str) -> None:
    if scope not in principal.scopes:
        raise PermissionDeniedError("mcp.forbidden", f"缺少 scope:{scope}")


@dataclass(frozen=True)
class BlogClient:
    """blog-service 调用封装:读走公开 API,写走管理 API。"""

    client: httpx.AsyncClient
    settings: Settings

    def _url(self, path: str) -> str:
        return _base(self.settings.blog_base_url) + "/v1/blog/" + path

    async def public_get(
        self, path: str, *, params: dict[str, Any] | None = None
    ) -> Any:
        return await self._request("GET", self._url(path), params=params)

    async def admin_request(
        self,
        method: str,
        path: str,
        principal: MCPPrincipal,
        *,
        json: dict[str, Any] | None = None,
    ) -> Any:
        if not self.settings.blog_internal_secret:
            raise ToolFailure(
                "博客管理接口未配置(API_GATEWAY__BLOG_INTERNAL_SECRET 为空)"
            )
        headers = {
            SECRET_HEADER: self.settings.blog_internal_secret,
            "X-Account-Id": principal.account_id,
            "X-Api-Key-Id": principal.api_key_id,
        }
        return await self._request(
            method, self._url("admin/" + path), json=json, headers=headers
        )

    async def _request(
        self,
        method: str,
        url: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        try:
            response = await self.client.request(
                method, url, json=json, params=params, headers=headers
            )
        except httpx.HTTPError as exc:
            raise ToolFailure(f"博客服务不可达:{exc}") from exc
        if response.status_code >= 400:
            raise ToolFailure(_error_message(response))
        if response.status_code == 204 or not response.content:
            return {}
        return response.json()


def _error_message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        body = {}
    message = body.get("message") if isinstance(body, dict) else None
    return str(message or f"博客服务返回 HTTP {response.status_code}")


def _tool_result(text: str, *, is_error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def _json_result(payload: Any) -> dict[str, Any]:
    return _tool_result(json.dumps(payload, ensure_ascii=False, default=str))


def _str_arg(args: dict[str, Any], name: str, *, required: bool = False) -> str | None:
    value = args.get(name)
    if value is None or value == "":
        if required:
            raise ToolFailure(f"缺少参数:{name}")
        return None
    if not isinstance(value, str):
        raise ToolFailure(f"参数 {name} 必须是字符串")
    return value


def _int_arg(
    args: dict[str, Any],
    name: str,
    *,
    required: bool = False,
    minimum: int | None = None,
    maximum: int | None = None,
    default: int | None = None,
) -> int | None:
    value = args.get(name)
    if value is None:
        if required:
            raise ToolFailure(f"缺少参数:{name}")
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ToolFailure(f"参数 {name} 必须是整数")
    if minimum is not None and value < minimum:
        raise ToolFailure(f"参数 {name} 不能小于 {minimum}")
    if maximum is not None and value > maximum:
        raise ToolFailure(f"参数 {name} 不能大于 {maximum}")
    return value


def _slug_arg(args: dict[str, Any]) -> str:
    slug = _str_arg(args, "slug", required=True)
    assert slug is not None  # required=True 已保证
    if not _SLUG_PATTERN.match(slug):
        raise ToolFailure("slug 只能包含小写字母、数字和连字符")
    return slug


_FRONTMATTER_KEYS = (
    "title",
    "description",
    "date",
    "updated",
    "tags",
    "series",
    "series_order",
    "lang",
    "demo",
)


def _frontmatter(args: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for name in _FRONTMATTER_KEYS:
        if name in args and args[name] is not None:
            payload[name] = args[name]
    if "seriesOrder" in args and args["seriesOrder"] is not None:
        payload["series_order"] = args["seriesOrder"]
    return payload


async def _list_posts(
    blog: BlogClient, principal: MCPPrincipal, args: dict[str, Any]
) -> Any:
    params: dict[str, Any] = {
        "limit": _int_arg(args, "limit", minimum=1, maximum=100, default=20),
        "offset": _int_arg(args, "offset", minimum=0, default=0),
    }
    for name in ("tag", "series", "q"):
        value = _str_arg(args, name)
        if value:
            params[name] = value
    year = _int_arg(args, "year", minimum=1)
    if year is not None:
        params["year"] = year
    return await blog.public_get("posts", params=params)


async def _get_post(
    blog: BlogClient, principal: MCPPrincipal, args: dict[str, Any]
) -> Any:
    return await blog.public_get("posts/" + _slug_arg(args))


async def _list_taxonomy(
    blog: BlogClient, principal: MCPPrincipal, args: dict[str, Any]
) -> Any:
    tags, series, archive = await asyncio.gather(
        blog.public_get("tags"),
        blog.public_get("series"),
        blog.public_get("archive"),
    )
    return {"tags": tags, "series": series, "archive": archive}


async def _create_post(
    blog: BlogClient, principal: MCPPrincipal, args: dict[str, Any]
) -> Any:
    payload = _frontmatter(args)
    payload["slug"] = _slug_arg(args)
    payload["content"] = _str_arg(args, "content", required=True)
    status = _str_arg(args, "status") or "draft"
    if status not in {"draft", "published"}:
        raise ToolFailure("status 只能是 draft 或 published")
    payload["status"] = status
    return await blog.admin_request("POST", "posts", principal=principal, json=payload)


async def _update_post(
    blog: BlogClient, principal: MCPPrincipal, args: dict[str, Any]
) -> Any:
    slug = _slug_arg(args)
    payload = _frontmatter(args)
    payload["expected_version"] = _int_arg(
        args, "expected_version", required=True, minimum=1
    )
    content = _str_arg(args, "content")
    if content is not None:
        payload["content"] = content
    if len(payload) == 1:
        raise ToolFailure("没有可更新的字段")
    return await blog.admin_request(
        "PATCH", f"posts/{slug}", principal=principal, json=payload
    )


def _transition(action: str):
    async def handler(
        blog: BlogClient, principal: MCPPrincipal, args: dict[str, Any]
    ) -> Any:
        slug = _slug_arg(args)
        payload = {
            "expected_version": _int_arg(
                args, "expected_version", required=True, minimum=1
            )
        }
        return await blog.admin_request(
            "POST", f"posts/{slug}/{action}", principal=principal, json=payload
        )

    return handler


async def _delete_post(
    blog: BlogClient, principal: MCPPrincipal, args: dict[str, Any]
) -> Any:
    slug = _slug_arg(args)
    confirm = _str_arg(args, "confirm_slug", required=True)
    if confirm != slug:
        raise ToolFailure("confirm_slug 必须与 slug 完全一致")
    payload = {
        "expected_version": _int_arg(args, "expected_version", required=True, minimum=1)
    }
    return await blog.admin_request(
        "POST", f"posts/{slug}/delete", principal=principal, json=payload
    )


async def _list_revisions(
    blog: BlogClient, principal: MCPPrincipal, args: dict[str, Any]
) -> Any:
    return await blog.admin_request(
        "GET", f"posts/{_slug_arg(args)}/revisions", principal=principal
    )


async def _rollback_post(
    blog: BlogClient, principal: MCPPrincipal, args: dict[str, Any]
) -> Any:
    slug = _slug_arg(args)
    payload = {
        "expected_version": _int_arg(
            args, "expected_version", required=True, minimum=1
        ),
        "revision_id": _str_arg(args, "revision_id", required=True),
    }
    return await blog.admin_request(
        "POST", f"posts/{slug}/rollback", principal=principal, json=payload
    )


async def _create_preview_link(
    blog: BlogClient, principal: MCPPrincipal, args: dict[str, Any]
) -> Any:
    slug = _slug_arg(args)
    return await blog.admin_request(
        "POST", f"posts/{slug}/preview-link", principal=principal
    )


async def _upload_image(
    blog: BlogClient, principal: MCPPrincipal, args: dict[str, Any]
) -> Any:
    payload = {
        "filename": _str_arg(args, "filename") or "image",
        "content_type": _str_arg(args, "content_type", required=True),
        "content_base64": _str_arg(args, "content_base64", required=True),
    }
    alt = _str_arg(args, "alt")
    if alt is not None:
        payload["alt"] = alt
    return await blog.admin_request("POST", "media", principal=principal, json=payload)


ToolHandler = Callable[[BlogClient, MCPPrincipal, dict[str, Any]], Awaitable[Any]]

HANDLERS: dict[str, ToolHandler] = {
    "list_posts": _list_posts,
    "get_post": _get_post,
    "list_taxonomy": _list_taxonomy,
    "create_post": _create_post,
    "update_post": _update_post,
    "publish_post": _transition("publish"),
    "unpublish_post": _transition("unpublish"),
    "archive_post": _transition("archive"),
    "delete_post": _delete_post,
    "restore_post": _transition("restore"),
    "list_revisions": _list_revisions,
    "rollback_post": _rollback_post,
    "create_preview_link": _create_preview_link,
    "upload_image": _upload_image,
}

#: 写工具:除 scope 外还要求账号有效角色为 admin
WRITE_TOOLS = frozenset(
    {
        "create_post",
        "update_post",
        "publish_post",
        "unpublish_post",
        "archive_post",
        "delete_post",
        "restore_post",
        "rollback_post",
        "create_preview_link",
        "upload_image",
    }
)

#: 需要管理员角色的工具:全部写工具 + 含草稿快照的修订历史
ADMIN_TOOLS = WRITE_TOOLS | {"list_revisions"}

_SLUG_SCHEMA = {
    "type": "string",
    "pattern": "^[a-z0-9][a-z0-9-]*$",
    "description": "文章 slug(小写字母、数字、连字符)",
}
_VERSION_SCHEMA = {
    "type": "integer",
    "minimum": 1,
    "description": "乐观锁版本号,取自上一次读/写结果",
}
_FRONTMATTER_PROPERTIES: dict[str, Any] = {
    "title": {"type": "string", "maxLength": 80},
    "description": {"type": "string", "maxLength": 200},
    "date": {"type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$"},
    "updated": {"type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$"},
    "tags": {
        "type": "array",
        "items": {"type": "string", "maxLength": 24},
        "minItems": 1,
        "maxItems": 6,
    },
    "series": {"type": "string", "maxLength": 40},
    "series_order": {"type": "integer", "minimum": 1},
    "lang": {"type": "string", "enum": ["ts", "python", "mixed"]},
    "demo": {"type": "object"},
}


def _tool(
    name: str,
    description: str,
    properties: dict[str, Any],
    required: tuple[str, ...] = (),
    *,
    read_only: bool = False,
    destructive: bool = False,
    idempotent: bool = False,
) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = list(required)
    return {
        "name": TOOL_PREFIX + name,
        "description": description,
        "inputSchema": schema,
        "annotations": {
            "readOnlyHint": read_only,
            "destructiveHint": destructive,
            "idempotentHint": idempotent,
            "openWorldHint": False,
        },
    }


def tool_catalog() -> list[dict[str, Any]]:
    """14 个工具的 MCP 目录(全部列出,写权限在调用时判定)。"""
    return [
        _tool(
            "list_posts",
            "列出已发布文章(可按标签/系列/年份/关键词过滤,支持分页)",
            {
                "tag": {"type": "string"},
                "series": {"type": "string"},
                "year": {"type": "integer", "minimum": 1},
                "q": {"type": "string", "description": "标题/描述/正文关键词"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                "offset": {"type": "integer", "minimum": 0},
            },
            read_only=True,
            idempotent=True,
        ),
        _tool(
            "get_post",
            "读取一篇已发布文章的正文与元数据",
            {"slug": _SLUG_SCHEMA},
            ("slug",),
            read_only=True,
            idempotent=True,
        ),
        _tool(
            "list_taxonomy",
            "读取标签、系列与归档聚合(含系列内文章与年份分组)",
            {},
            read_only=True,
            idempotent=True,
        ),
        _tool(
            "create_post",
            "新建文章;status=draft 为草稿,published 直接发布",
            {
                "slug": _SLUG_SCHEMA,
                "content": {"type": "string", "description": "MDX 正文"},
                "status": {"type": "string", "enum": ["draft", "published"]},
                **_FRONTMATTER_PROPERTIES,
            },
            ("slug", "title", "description", "date", "tags", "content"),
        ),
        _tool(
            "update_post",
            "局部更新文章(必须带 expected_version,冲突返回版本错误)",
            {
                "slug": _SLUG_SCHEMA,
                "expected_version": _VERSION_SCHEMA,
                "content": {"type": "string"},
                **_FRONTMATTER_PROPERTIES,
            },
            ("slug", "expected_version"),
        ),
        _tool(
            "publish_post",
            "发布草稿或重新发布已下线文章",
            {"slug": _SLUG_SCHEMA, "expected_version": _VERSION_SCHEMA},
            ("slug", "expected_version"),
            idempotent=True,
        ),
        _tool(
            "unpublish_post",
            "下线文章(回到草稿态,公开面立即不可见)",
            {"slug": _SLUG_SCHEMA, "expected_version": _VERSION_SCHEMA},
            ("slug", "expected_version"),
            idempotent=True,
        ),
        _tool(
            "archive_post",
            "归档文章(不再对外展示,但保留内容)",
            {"slug": _SLUG_SCHEMA, "expected_version": _VERSION_SCHEMA},
            ("slug", "expected_version"),
            idempotent=True,
        ),
        _tool(
            "delete_post",
            "软删文章;必须传 confirm_slug 且与 slug 一致",
            {
                "slug": _SLUG_SCHEMA,
                "expected_version": _VERSION_SCHEMA,
                "confirm_slug": {"type": "string"},
            },
            ("slug", "expected_version", "confirm_slug"),
            destructive=True,
        ),
        _tool(
            "restore_post",
            "恢复一篇软删的文章",
            {"slug": _SLUG_SCHEMA, "expected_version": _VERSION_SCHEMA},
            ("slug", "expected_version"),
            idempotent=True,
        ),
        _tool(
            "list_revisions",
            "列出文章的修订历史(含版本快照)",
            {"slug": _SLUG_SCHEMA},
            ("slug",),
            read_only=True,
            idempotent=True,
        ),
        _tool(
            "rollback_post",
            "把文章内容回滚到指定修订版本(保留当前发布状态)",
            {
                "slug": _SLUG_SCHEMA,
                "expected_version": _VERSION_SCHEMA,
                "revision_id": {"type": "string"},
            },
            ("slug", "expected_version", "revision_id"),
        ),
        _tool(
            "create_preview_link",
            "为文章(含草稿/归档)签发限时预览链接,返回可分享的 URL",
            {"slug": _SLUG_SCHEMA},
            ("slug",),
            idempotent=False,
        ),
        _tool(
            "upload_image",
            "上传 PNG/JPEG/GIF/WebP 图片(Base64),返回 URL 与正文 Markdown",
            {
                "filename": {"type": "string", "maxLength": 255},
                "content_type": {
                    "type": "string",
                    "enum": ["image/png", "image/jpeg", "image/gif", "image/webp"],
                },
                "content_base64": {
                    "type": "string",
                    "description": "图片的 Base64 编码(单张上限 5MB)",
                },
                "alt": {
                    "type": "string",
                    "maxLength": 200,
                    "description": "图片说明(无障碍 alt 文本),缺省用文件名",
                },
            },
            ("content_type", "content_base64"),
        ),
    ]


async def call_tool(
    blog: BlogClient,
    principal: MCPPrincipal,
    name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """执行工具;业务失败转 isError,协议/权限失败向上抛 AppError。"""
    if not name.startswith(TOOL_PREFIX):
        return _tool_result(f"未知工具:{name}", is_error=True)
    short = name.removeprefix(TOOL_PREFIX)
    handler = HANDLERS.get(short)
    if handler is None:
        return _tool_result(f"未知工具:{name}", is_error=True)
    if short in ADMIN_TOOLS and not principal.is_admin:
        raise PermissionDeniedError(
            "mcp.writer_forbidden", "仅管理员账号可以写/管理博客"
        )
    try:
        result = await handler(blog, principal, arguments)
    except ToolFailure as exc:
        return _tool_result(str(exc), is_error=True)
    except AppError as exc:
        return _tool_result(exc.message, is_error=True)
    return _json_result(result)


async def list_resources(blog: BlogClient) -> list[dict[str, Any]]:
    """文章资源目录:URI 形如 blog://posts/<slug>。"""
    posts = await blog.public_get("posts", params={"limit": 100, "offset": 0})
    return [
        {
            "uri": RESOURCE_PREFIX + str(post["slug"]),
            "name": str(post["slug"]),
            "title": str(post.get("frontmatter", {}).get("title") or post["slug"]),
            "mimeType": "text/markdown",
        }
        for post in posts
        if isinstance(post, dict) and post.get("slug")
    ]


async def read_resource(blog: BlogClient, uri: str) -> list[dict[str, Any]]:
    if not uri.startswith(RESOURCE_PREFIX):
        raise NotFoundError("mcp.resource_not_found", "资源 URI 无效")
    slug = uri.removeprefix(RESOURCE_PREFIX)
    if not _SLUG_PATTERN.match(slug):
        raise NotFoundError("mcp.resource_not_found", "资源 URI 无效")
    try:
        post = await blog.public_get("posts/" + slug)
    except ToolFailure as exc:
        raise NotFoundError("mcp.resource_not_found", str(exc)) from exc
    return [
        {
            "uri": uri,
            "mimeType": "text/markdown",
            "text": str(post.get("content") or ""),
        }
    ]


async def handle_jsonrpc(
    blog: BlogClient,
    settings: Settings,
    principal: MCPPrincipal,
    payload: dict[str, Any],
    *,
    protocol_version: str = PROTOCOL_VERSION_LEGACY,
) -> dict[str, Any]:
    """按协议栈分派 JSON-RPC 方法(与 orchestrator 公开 MCP 语义一致)。"""
    stateless = protocol_version == PROTOCOL_VERSION_STATELESS
    method = payload.get("method")
    params = payload.get("params") or {}
    if stateless and method == "server/discover":
        return discover_result()
    if method == "initialize":
        return {
            "protocolVersion": (
                PROTOCOL_VERSION_STATELESS if stateless else PROTOCOL_VERSION_LEGACY
            ),
            "capabilities": dict(SERVER_CAPABILITIES),
            "serverInfo": dict(SERVER_INFO),
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        _require_scope(principal, READ_SCOPE)
        return {"tools": tool_catalog()}
    if method == "tools/call":
        _require_scope(principal, CALL_SCOPE)
        name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return _tool_result("arguments 必须是对象", is_error=True)
        return await call_tool(blog, principal, name, arguments)
    if method == "resources/list":
        _require_scope(principal, RESOURCE_SCOPE)
        return {"resources": await list_resources(blog)}
    if method == "resources/read":
        _require_scope(principal, RESOURCE_SCOPE)
        return {"contents": await read_resource(blog, str(params.get("uri") or ""))}
    if stateless or method == "server/discover":
        raise MCPMethodNotFoundError(str(method))
    raise NotFoundError("mcp.method_not_found", f"未知 MCP 方法:{method}")
