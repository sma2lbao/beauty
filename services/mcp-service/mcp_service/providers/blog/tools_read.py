"""博客 MCP 只读工具。"""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from mcp_service.runtime import ScopedMCPServer

from .client import BlogClient, ToolFailure
from .guide import BLOG_MCP_GUIDE
from .models import SLUG_PATTERN, ToolOutput

Slug = Annotated[str, Field(pattern=SLUG_PATTERN, description="文章或专题 slug")]

READ_SCOPE = "mcp:tools:read"


async def _wrap(coro: Any) -> ToolOutput:
    try:
        return ToolOutput(data=await coro)
    except ToolFailure as exc:
        raise ToolError(str(exc)) from exc


def register_read_tools(server: ScopedMCPServer, blog: BlogClient) -> dict[str, str]:
    policies: dict[str, str] = {}

    def tool(
        name: str, description: str, *, idempotent: bool = True, admin: bool = False
    ):
        def decorator(fn):
            server.tool(
                name=name,
                description=description,
                annotations=ToolAnnotations(
                    readOnlyHint=True,
                    destructiveHint=False,
                    idempotentHint=idempotent,
                    openWorldHint=False,
                ),
                structured_output=True,
            )(fn)
            policies[name] = "admin" if admin else "read"
            return fn

        return decorator

    @tool("guide", "获取博客 MCP 操作指引；首次使用先读")
    async def guide() -> ToolOutput:
        return ToolOutput(text=BLOG_MCP_GUIDE)

    @tool("list_posts", "列出已发布文章（按标签/系列/专题/年份/关键词过滤，分页）")
    async def list_posts(
        tag: str | None = None,
        series: str | None = None,
        topic: Annotated[str | None, Field(pattern=SLUG_PATTERN)] = None,
        year: Annotated[int | None, Field(ge=1)] = None,
        q: str | None = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 20,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> ToolOutput:
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        for key, value in (
            ("tag", tag),
            ("series", series),
            ("topic", topic),
            ("q", q),
            ("year", year),
        ):
            if value is not None:
                params[key] = value
        return await _wrap(blog.public_get("posts", params=params))

    @tool("get_post", "读取一篇已发布文章的正文与元数据")
    async def get_post(slug: Slug) -> ToolOutput:
        return await _wrap(blog.public_get("posts/" + slug))

    @tool("list_taxonomy", "读取标签、系列与归档聚合")
    async def list_taxonomy() -> ToolOutput:
        tags, series, archive = await asyncio.gather(
            blog.public_get("tags"),
            blog.public_get("series"),
            blog.public_get("archive"),
        )
        return ToolOutput(data={"tags": tags, "series": series, "archive": archive})

    @tool("list_topics", "列出连载中/已完成的专题")
    async def list_topics() -> ToolOutput:
        return await _wrap(blog.public_get("topics"))

    @tool("get_topic", "读取专题详情：导读、来源许可与章节目录")
    async def get_topic(slug: Slug) -> ToolOutput:
        return await _wrap(blog.public_get("topics/" + slug))

    @tool(
        "list_revisions",
        "列出修订历史（含版本快照，仅管理员）",
        admin=True,
    )
    async def list_revisions(slug: Slug) -> ToolOutput:
        from mcp_service.auth import current_principal

        return await _wrap(
            blog.admin_request("GET", f"posts/{slug}/revisions", current_principal())
        )

    return policies
