"""博客 MCP 工具执行器:参数校验、读写 handler 与权限门。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

from common.errors import AppError, PermissionDeniedError

from api_gateway.services.blog_mcp_catalog import TOOL_PREFIX

from .client import BlogClient
from .guide import BLOG_MCP_GUIDE
from .protocol import _SLUG_PATTERN, MCPPrincipal, ToolFailure, ToolText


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
    "topic",
    "topic_order",
    "topic_part",
    "source_url",
    "visibility",
    "lang",
    "demo",
)

#: 前端/文档里常见的 camelCase 入参,统一翻成管理 API 的 snake_case
_FRONTMATTER_ALIASES = (
    ("seriesOrder", "series_order"),
    ("topicOrder", "topic_order"),
    ("topicPart", "topic_part"),
    ("sourceUrl", "source_url"),
)

_TOPIC_KEYS = (
    "title",
    "subtitle",
    "description",
    "intro",
    "cover_key",
    "status",
    "kind",
    "lang",
    "source",
    "sort_order",
    "visibility",
)


def _frontmatter(args: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for name in _FRONTMATTER_KEYS:
        if name in args and args[name] is not None:
            payload[name] = args[name]
    for camel, snake in _FRONTMATTER_ALIASES:
        if camel in args and args[camel] is not None:
            payload[snake] = args[camel]
    return payload


def _topic_payload(args: dict[str, Any]) -> dict[str, Any]:
    return {
        name: args[name]
        for name in _TOPIC_KEYS
        if name in args and args[name] is not None
    }


async def _list_posts(
    blog: BlogClient, principal: MCPPrincipal, args: dict[str, Any]
) -> Any:
    params: dict[str, Any] = {
        "limit": _int_arg(args, "limit", minimum=1, maximum=100, default=20),
        "offset": _int_arg(args, "offset", minimum=0, default=0),
    }
    for name in ("tag", "series", "topic", "q"):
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


async def _list_topics(
    blog: BlogClient, principal: MCPPrincipal, args: dict[str, Any]
) -> Any:
    return await blog.public_get("topics")


async def _get_topic(
    blog: BlogClient, principal: MCPPrincipal, args: dict[str, Any]
) -> Any:
    return await blog.public_get("topics/" + _slug_arg(args))


async def _create_topic(
    blog: BlogClient, principal: MCPPrincipal, args: dict[str, Any]
) -> Any:
    payload = _topic_payload(args)
    payload["slug"] = _slug_arg(args)
    for required in ("title", "description"):
        if not payload.get(required):
            raise ToolFailure(f"缺少参数:{required}")
    return await blog.admin_request("POST", "topics", principal=principal, json=payload)


async def _update_topic(
    blog: BlogClient, principal: MCPPrincipal, args: dict[str, Any]
) -> Any:
    slug = _slug_arg(args)
    payload = _topic_payload(args)
    payload["expected_version"] = _int_arg(
        args, "expected_version", required=True, minimum=1
    )
    if len(payload) == 1:
        raise ToolFailure("没有可更新的字段")
    return await blog.admin_request(
        "PATCH", f"topics/{slug}", principal=principal, json=payload
    )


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
    visibility = _str_arg(args, "visibility")
    if visibility is not None:
        if visibility not in {"public", "private"}:
            raise ToolFailure("visibility 只能是 public 或 private")
        payload["visibility"] = visibility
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
    "list_topics": _list_topics,
    "get_topic": _get_topic,
    "create_topic": _create_topic,
    "update_topic": _update_topic,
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
        "create_topic",
        "update_topic",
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
