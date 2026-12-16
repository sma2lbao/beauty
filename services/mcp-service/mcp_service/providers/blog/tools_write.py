"""博客 MCP 写工具。"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from mcp_service.auth import current_principal
from mcp_service.runtime import ScopedMCPServer

from .client import BlogClient, ToolFailure
from .models import SLUG_PATTERN, ToolOutput, TopicSource

Slug = Annotated[str, Field(pattern=SLUG_PATTERN, description="文章或专题 slug")]
Version = Annotated[int, Field(ge=1, description="乐观锁版本号")]
Date = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]
Tag = Annotated[str, Field(max_length=24)]
Title = Annotated[str, Field(max_length=80)]
Description = Annotated[str, Field(max_length=200)]


def _clean(payload: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in payload.items() if value is not None}


def _post_fields(
    *,
    title: str | None = None,
    description: str | None = None,
    date: str | None = None,
    updated: str | None = None,
    tags: list[str] | None = None,
    series: str | None = None,
    series_order: int | None = None,
    topic: str | None = None,
    topic_order: int | None = None,
    topic_part: str | None = None,
    source_url: str | None = None,
    visibility: str | None = None,
    lang: str | None = None,
    demo: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return _clean(
        {
            "title": title,
            "description": description,
            "date": date,
            "updated": updated,
            "tags": tags,
            "series": series,
            "series_order": series_order,
            "topic": topic,
            "topic_order": topic_order,
            "topic_part": topic_part,
            "source_url": source_url,
            "visibility": visibility,
            "lang": lang,
            "demo": demo,
        }
    )


def _topic_fields(
    *,
    title: str | None = None,
    subtitle: str | None = None,
    description: str | None = None,
    intro: str | None = None,
    cover_key: str | None = None,
    status: str | None = None,
    kind: str | None = None,
    lang: str | None = None,
    source: TopicSource | None = None,
    sort_order: int | None = None,
    visibility: str | None = None,
) -> dict[str, Any]:
    payload = _clean(
        {
            "title": title,
            "subtitle": subtitle,
            "description": description,
            "intro": intro,
            "cover_key": cover_key,
            "status": status,
            "kind": kind,
            "lang": lang,
            "sort_order": sort_order,
            "visibility": visibility,
        }
    )
    if source is not None:
        payload["source"] = source.model_dump(exclude_none=True)
    return payload


async def _admin(
    blog: BlogClient, method: str, path: str, payload: dict[str, Any] | None = None
) -> ToolOutput:
    try:
        result = await blog.admin_request(
            method, path, current_principal(), json=payload
        )
    except ToolFailure as exc:
        raise ToolError(str(exc)) from exc
    return ToolOutput(data=result)


def register_write_tools(server: ScopedMCPServer, blog: BlogClient) -> dict[str, str]:
    policies: dict[str, str] = {}

    def tool(
        name: str,
        description: str,
        *,
        idempotent: bool = False,
        destructive: bool = False,
    ):
        def decorator(fn):
            server.tool(
                name=name,
                description=description,
                annotations=ToolAnnotations(
                    readOnlyHint=False,
                    destructiveHint=destructive,
                    idempotentHint=idempotent,
                    openWorldHint=False,
                ),
                structured_output=True,
            )(fn)
            policies[name] = "write"
            return fn

        return decorator

    @tool("create_topic", "新建专题（章节的容器）；slug 建后不可改")
    async def create_topic(
        slug: Slug,
        title: Title,
        description: Description,
        subtitle: Annotated[str | None, Field(max_length=160)] = None,
        intro: str | None = None,
        cover_key: Annotated[str | None, Field(max_length=200)] = None,
        status: Literal["ongoing", "completed", "archived"] | None = None,
        kind: Literal["original", "translation", "reprint"] | None = None,
        lang: Literal["ts", "python", "mixed"] | None = None,
        source: TopicSource | None = None,
        sort_order: int | None = None,
        visibility: Literal["public", "private"] | None = None,
    ) -> ToolOutput:
        payload = _topic_fields(
            title=title,
            subtitle=subtitle,
            description=description,
            intro=intro,
            cover_key=cover_key,
            status=status,
            kind=kind,
            lang=lang,
            source=source,
            sort_order=sort_order,
            visibility=visibility,
        )
        payload["slug"] = slug
        return await _admin(blog, "POST", "topics", payload)

    @tool("update_topic", "局部更新专题；必须带 expected_version")
    async def update_topic(
        slug: Slug,
        expected_version: Version,
        title: Title | None = None,
        subtitle: Annotated[str | None, Field(max_length=160)] = None,
        description: Description | None = None,
        intro: str | None = None,
        cover_key: Annotated[str | None, Field(max_length=200)] = None,
        status: Literal["ongoing", "completed", "archived"] | None = None,
        kind: Literal["original", "translation", "reprint"] | None = None,
        lang: Literal["ts", "python", "mixed"] | None = None,
        source: TopicSource | None = None,
        sort_order: int | None = None,
        visibility: Literal["public", "private"] | None = None,
    ) -> ToolOutput:
        payload = _topic_fields(
            title=title,
            subtitle=subtitle,
            description=description,
            intro=intro,
            cover_key=cover_key,
            status=status,
            kind=kind,
            lang=lang,
            source=source,
            sort_order=sort_order,
            visibility=visibility,
        )
        payload["expected_version"] = expected_version
        if len(payload) == 1:
            raise ToolError("没有可更新的字段")
        return await _admin(blog, "PATCH", f"topics/{slug}", payload)

    @tool("create_post", "新建文章；status=draft 为草稿、published 直接发布")
    async def create_post(
        slug: Slug,
        title: Title,
        description: Description,
        date: Date,
        tags: Annotated[list[Tag], Field(min_length=1, max_length=6)],
        content: str,
        status: Literal["draft", "published"] = "draft",
        updated: Date | None = None,
        series: Annotated[str | None, Field(max_length=40)] = None,
        series_order: Annotated[int | None, Field(ge=1)] = None,
        topic: Annotated[str | None, Field(pattern=SLUG_PATTERN)] = None,
        topic_order: Annotated[int | None, Field(ge=1)] = None,
        topic_part: Annotated[str | None, Field(max_length=80)] = None,
        source_url: Annotated[str | None, Field(max_length=500)] = None,
        visibility: Literal["public", "private"] | None = None,
        lang: Literal["ts", "python", "mixed"] | None = None,
        demo: dict[str, Any] | None = None,
    ) -> ToolOutput:
        payload = _post_fields(
            title=title,
            description=description,
            date=date,
            updated=updated,
            tags=tags,
            series=series,
            series_order=series_order,
            topic=topic,
            topic_order=topic_order,
            topic_part=topic_part,
            source_url=source_url,
            visibility=visibility,
            lang=lang,
            demo=demo,
        )
        payload.update(slug=slug, content=content, status=status)
        return await _admin(blog, "POST", "posts", payload)

    @tool("update_post", "局部更新文章；必须带 expected_version")
    async def update_post(
        slug: Slug,
        expected_version: Version,
        title: Title | None = None,
        description: Description | None = None,
        date: Date | None = None,
        updated: Date | None = None,
        tags: Annotated[list[Tag] | None, Field(min_length=1, max_length=6)] = None,
        series: Annotated[str | None, Field(max_length=40)] = None,
        series_order: Annotated[int | None, Field(ge=1)] = None,
        topic: Annotated[str | None, Field(pattern=SLUG_PATTERN)] = None,
        topic_order: Annotated[int | None, Field(ge=1)] = None,
        topic_part: Annotated[str | None, Field(max_length=80)] = None,
        source_url: Annotated[str | None, Field(max_length=500)] = None,
        visibility: Literal["public", "private"] | None = None,
        lang: Literal["ts", "python", "mixed"] | None = None,
        demo: dict[str, Any] | None = None,
        content: str | None = None,
    ) -> ToolOutput:
        payload = _post_fields(
            title=title,
            description=description,
            date=date,
            updated=updated,
            tags=tags,
            series=series,
            series_order=series_order,
            topic=topic,
            topic_order=topic_order,
            topic_part=topic_part,
            source_url=source_url,
            visibility=visibility,
            lang=lang,
            demo=demo,
        )
        if content is not None:
            payload["content"] = content
        payload["expected_version"] = expected_version
        if len(payload) == 1:
            raise ToolError("没有可更新的字段")
        return await _admin(blog, "PATCH", f"posts/{slug}", payload)

    def transition(action: str, description: str, *, idempotent: bool = True):
        @tool(f"{action}_post", description, idempotent=idempotent)
        async def _transition(slug: Slug, expected_version: Version) -> ToolOutput:
            return await _admin(
                blog,
                "POST",
                f"posts/{slug}/{action}",
                {"expected_version": expected_version},
            )

        return _transition

    transition("publish", "发布草稿或重新发布已下线/归档文章")
    transition("unpublish", "下线文章（回到草稿态）")
    transition("archive", "归档文章（保留内容但不再对外展示）")
    transition("restore", "恢复一篇软删的文章", idempotent=False)

    @tool(
        "delete_post",
        "软删文章；必须传 confirm_slug 且与 slug 一致",
        destructive=True,
    )
    async def delete_post(
        slug: Slug, expected_version: Version, confirm_slug: str
    ) -> ToolOutput:
        if confirm_slug != slug:
            raise ToolError("confirm_slug 必须与 slug 完全一致")
        return await _admin(
            blog,
            "POST",
            f"posts/{slug}/delete",
            {"expected_version": expected_version},
        )

    @tool("rollback_post", "把内容回滚到指定修订，保留当前发布状态")
    async def rollback_post(
        slug: Slug, expected_version: Version, revision_id: str
    ) -> ToolOutput:
        return await _admin(
            blog,
            "POST",
            f"posts/{slug}/rollback",
            {
                "expected_version": expected_version,
                "revision_id": revision_id,
            },
        )

    @tool("create_preview_link", "为文章签发限时预览链接")
    async def create_preview_link(slug: Slug) -> ToolOutput:
        return await _admin(blog, "POST", f"posts/{slug}/preview-link")

    @tool("upload_image", "上传图片（Base64，解码后 ≤5MB）并返回 Markdown")
    async def upload_image(
        content_type: Literal["image/png", "image/jpeg", "image/gif", "image/webp"],
        content_base64: str,
        filename: Annotated[str, Field(max_length=255)] = "image",
        alt: Annotated[str | None, Field(max_length=200)] = None,
        visibility: Literal["public", "private"] | None = None,
    ) -> ToolOutput:
        payload: dict[str, Any] = {
            "filename": filename,
            "content_type": content_type,
            "content_base64": content_base64,
        }
        if alt is not None:
            payload["alt"] = alt
        if visibility is not None:
            payload["visibility"] = visibility
        return await _admin(blog, "POST", "media", payload)

    return policies
