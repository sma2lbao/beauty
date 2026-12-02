"""公开博客 MCP Server:JSON-RPC 方法、工具目录与 account-service 鉴权。

传输与公开 MCP 契约对齐 agent-orchestrator(见 docs/contracts/mcp-dual-stack.md):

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
from api_gateway.services.blog_mcp_catalog import (
    SLUG_PATTERN,
    TOOL_PREFIX,
    tool_catalog,
)

#: 有状态会话栈(不带版本头的老客户端也落这里)
PROTOCOL_VERSION_LEGACY = "2025-03-26"
#: 无状态自包含栈(每请求自带版本头,不建会话)
PROTOCOL_VERSION_STATELESS = "2026-07-28"
#: 公告顺序:最新在前(server/discover 与错误响应共用)
SUPPORTED_PROTOCOL_VERSIONS = (PROTOCOL_VERSION_STATELESS, PROTOCOL_VERSION_LEGACY)

SERVER_INFO: dict[str, str] = {"name": "blog", "version": "0.1.0"}
SERVER_CAPABILITIES: dict[str, Any] = {"tools": {}, "resources": {}}
SERVER_INSTRUCTIONS = (
    "博客读写 MCP:读工具返回已发布文章,任意有效凭证可用;写/管理工具仅管理员账号可用。"
    "流程:先 list_taxonomy/list_posts 摸清内容,再 get_post 读正文;"
    "create_post 响应里的 version 就是后续 update/publish 要带的 expected_version,"
    "版本冲突(409)时重新取版本再重试;publish/unpublish/archive 对同一状态是 no-op,"
    "delete/restore 需匹配当前状态。"
    "完整操作指引见工具 mcp__blog__guide。"
)

#: 完整操作指引:由 `mcp__blog__guide` 直接返回,也给维护者当单一事实来源。
BLOG_MCP_GUIDE = """\
# 博客 MCP 操作指引

## 1. 能力与权限

- 认证:`Authorization: Bearer <API Key 或 OAuth token>`;scope 需要
  `mcp:tools:read`(列工具)与 `mcp:tools:call`(调工具),
  读文章资源另需 `artifacts:read`。
- 读工具:任意有效凭证可用,只返回**已发布**文章。
- 管理面:全部写工具与 `list_revisions` 要求账号有效角色为 `admin`;
  非管理员调用返回 JSON-RPC error(-32000,仅管理员账号可以写/管理博客)。
- 草稿、归档、软删文章在公开读里不可见,当前状态只能从写接口响应或
  `list_revisions` 观察。

## 2. 典型流程

### 2.1 只读查找

1. list_taxonomy:先看现有标签、系列与年份;
2. list_posts:按 tag/series/year/q 过滤,用 limit(≤100) + offset 翻页;
3. get_post:按 slug 取正文与元数据(frontmatter.draft 区分草稿/发布)。

### 2.2 新建并发布

1. (可选)upload_image:先传图,把返回的 markdown 贴进正文;
2. create_post:必填 slug/title/description/date/tags/content,status 缺省
   draft;响应里的 version 就是当前版本,记下来;
3. (可选)create_preview_link:给他人看草稿,返回带 token 的 url(默认 24h);
4. publish_post:expected_version 用 create_post 响应里的 version
   (预览链接不改变版本)。

### 2.3 修改已有文章

1. 取当前版本:上一次写响应里的 version,或 list_revisions
   (按 version 降序,第一条即当前版本);
2. update_post:只传要改的字段 + expected_version;
3. 返回 isError 且文本含“版本冲突”:按第 1 步重新取版本后重试,不要盲目重试。

### 2.4 状态流转

- draft --publish--> published --unpublish--> draft;
- published/draft --archive--> archived,publish_post 可从归档重新发布;
- delete_post 是软删(确认要删时再用),restore_post 恢复;
- 已处于目标状态时,重复 publish/unpublish/archive 是 no-op(版本不变)。

## 3. 参数与校验

- slug:^[a-z0-9][a-z0-9-]*$,全局唯一(含已软删),重复创建报 slug 冲突;
- title ≤ 80,description ≤ 200,date/updated 为 YYYY-MM-DD;
- tags 1-6 个,每个 1-24 字符且不能含斜杠;
- series ≤ 40 且必须与 seriesOrder(≥1)同时出现;
- lang ∈ ts/python/mixed;content 为 MDX;
- 发布门槛:title/description/content/tags 均非空,属系列必须有 seriesOrder,
  否则返回“文章还不能发布”。

## 4. 版本与并发

- 除 create_post 外,所有写工具都必须带 expected_version;
- 每次真实写入让 version+1,并落一条修订快照;
- 版本冲突返回 409(blog.version_conflict),详情带 current_version;
- 字段无变化的 update_post 不升版、不落修订(幂等);
- rollback_post 需要 revision_id(来自 list_revisions),只回滚正文与
  frontmatter,保留当前发布状态;回滚本身也是一次写入,会升版。

## 5. 错误处理

- 业务失败是工具级结果:isError=true + 中文说明,修正参数后可重试;
- 权限/scope 失败是 JSON-RPC error(-32000),改权限而不是改参数;
- 常见错误:文章不存在(404)、slug 冲突、版本冲突(409)、发布门槛、
  “文章未被删除,无需恢复”(409)、预览未配置(503)、图片超限(413);
- 写工具超时/5xx 时可能“已生效但没拿到响应”:重试前先读一次确认;
  create_post 不幂等(重复创建会冲突);
- 返回里的对象存储 URL 保持原样,不要改写。

## 6. 图片与预览

- upload_image:content_type ∈ png/jpeg/gif/webp,content_base64 是原始
  字节的 Base64(解码后 ≤5MB),返回 url 与可直接贴进正文的 markdown;
- 正文图片限宽等比缩放;Markdown 紧随其后的“图注”会成为图注;
- 预览 token 绑定 slug 且默认 24h 过期,过期后重新调用
  create_preview_link。

## 7. 返回值

- 读工具返回博客公开 API 的 JSON(posts/post/taxonomy);
- 写工具返回管理面 JSON:slug/frontmatter/readingMinutes/content/version/
  status/deleted;
- resources/list + resources/read(blog://posts/<slug>)可读已发布正文,
  需要 artifacts:read scope。
"""

READ_SCOPE = "mcp:tools:read"
CALL_SCOPE = "mcp:tools:call"
RESOURCE_SCOPE = "artifacts:read"
RESOURCE_PREFIX = "blog://posts/"
#: 单请求体上限:正文很小,但图片走 Base64(约 +33%)会到数 MB;
#: 8MB 覆盖 blog-service 默认 5MB 图片上限,同时挡住误传大文件。
MAX_PAYLOAD_BYTES = 8 * 1024 * 1024

_SLUG_PATTERN = re.compile(SLUG_PATTERN)


class MCPMethodNotFoundError(AppError):
    """本部署不支持的 MCP 方法:JSON-RPC -32601。"""

    def __init__(self, method: str) -> None:
        super().__init__("mcp.method_not_found", f"本部署不支持该方法:{method}")
        self.rpc_code = -32601


class ToolFailure(Exception):
    """工具级失败:转成 tools/call 的 isError 结果,不升级为协议错误。"""


@dataclass(frozen=True)
class ToolText:
    """工具直接返回 Markdown 文本(不经 JSON 序列化,如操作指引)。"""

    text: str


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


async def _guide(
    blog: BlogClient, principal: MCPPrincipal, args: dict[str, Any]
) -> ToolText:
    return ToolText(BLOG_MCP_GUIDE)


ToolHandler = Callable[[BlogClient, MCPPrincipal, dict[str, Any]], Awaitable[Any]]

HANDLERS: dict[str, ToolHandler] = {
    "guide": _guide,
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
    if isinstance(result, ToolText):
        return _tool_result(result.text)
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
            "instructions": SERVER_INSTRUCTIONS,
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
