"""博客 MCP 资源:已发布文章目录与正文读取。"""

from __future__ import annotations

from typing import Any

from common.errors import NotFoundError

from .client import BlogClient
from .protocol import _SLUG_PATTERN, RESOURCE_PREFIX, ToolFailure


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
