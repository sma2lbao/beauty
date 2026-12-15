"""API 数据契约。

对外输出刻意保持 apps/blog 现有 TS 类型(PostMeta/PostFrontmatter)的字段名:
`seriesOrder`、`readingMinutes` 用 alias,前端改造时不用重写映射层。
输入(管理写 API)用 snake_case,与 Python 侧一致。
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from blog_service.models.blog import (
    TOPIC_ARCHIVED,
    Media,
    Post,
    PostRevision,
)

SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*$")
DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class APIModel(BaseModel):
    """统一:允许按字段名构造,序列化按 alias 输出。"""

    model_config = ConfigDict(populate_by_name=True)


class DemoMeta(APIModel):
    """案例项目元信息(与 apps/blog 的 demoMetaSchema 对齐)。"""

    repo: str | None = Field(default=None, min_length=1)
    path: str | None = Field(default=None, min_length=1)
    commit: str | None = Field(default=None, min_length=1)
    language: Literal["typescript", "python", "mixed"] | None = None
    runtime: str | None = Field(default=None, min_length=1)
    run: str | None = Field(default=None, min_length=1)
    port: int | None = Field(default=None, ge=1, le=65535)
    status: Literal["idea", "building", "runnable", "archived"] = "idea"
    live: str | None = None


def _check_date(value: str | None) -> str | None:
    if value is None:
        return None
    if not DATE_PATTERN.match(value):
        raise ValueError("date 必须是 YYYY-MM-DD")
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:  # 2026-02-30 这类
        raise ValueError("date 不是合法日期") from exc
    return value


def _check_tags(tags: list[str]) -> list[str]:
    for tag in tags:
        if not 1 <= len(tag) <= 24:
            raise ValueError("标签长度必须是 1-24")
        if "/" in tag or "\\" in tag:
            raise ValueError("标签不能包含斜杠")
    return tags


def _check_topic_slug(value: str | None) -> str | None:
    if value is not None and not SLUG_PATTERN.match(value):
        raise ValueError("专题 slug 只能包含小写字母、数字和连字符")
    return value


def _check_topic_part(value: str | None) -> str | None:
    if value is not None and ("/" in value or "\\" in value):
        raise ValueError("专题分部名不能包含斜杠")
    return value


def _check_http_url(value: str | None) -> str | None:
    if value is None:
        return None
    if not value.startswith(("http://", "https://")):
        raise ValueError("URL 必须以 http:// 或 https:// 开头")
    return value


class FrontmatterIn(APIModel):
    """frontmatter 的写入契约(创建/更新共用)。"""

    title: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=200)
    date: str
    updated: str | None = None
    tags: list[str] = Field(min_length=1, max_length=6)
    series: str | None = Field(default=None, min_length=1, max_length=40)
    series_order: int | None = Field(default=None, ge=1, alias="seriesOrder")
    # 专题章节:topic 是专题 slug,topicPart 是可选的"部/篇"分组
    topic: str | None = Field(default=None, min_length=1, max_length=120)
    topic_order: int | None = Field(default=None, ge=1, alias="topicOrder")
    topic_part: str | None = Field(
        default=None, min_length=1, max_length=80, alias="topicPart"
    )
    source_url: str | None = Field(
        default=None, min_length=1, max_length=500, alias="sourceUrl"
    )
    visibility: Literal["public", "private"] = "public"
    lang: Literal["ts", "python", "mixed"] = "mixed"
    demo: DemoMeta | None = None

    _validate_date = field_validator("date", "updated")(_check_date)
    _validate_tags = field_validator("tags")(_check_tags)
    _validate_topic = field_validator("topic")(_check_topic_slug)
    _validate_topic_part = field_validator("topic_part")(_check_topic_part)
    _validate_source_url = field_validator("source_url")(_check_http_url)

    @field_validator("series")
    @classmethod
    def _check_series(cls, value: str | None) -> str | None:
        if value is not None and ("/" in value or "\\" in value):
            raise ValueError("系列名不能包含斜杠")
        return value

    @model_validator(mode="after")
    def _check_series_order(self) -> FrontmatterIn:
        if self.series and self.series_order is None:
            raise ValueError("文章属于系列时必须提供 seriesOrder")
        if self.series_order is not None and not self.series:
            raise ValueError("提供 seriesOrder 时必须同时提供 series")
        if self.topic and self.topic_order is None:
            raise ValueError("文章属于专题时必须提供 topicOrder")
        if self.topic_order is not None and not self.topic:
            raise ValueError("提供 topicOrder 时必须同时提供 topic")
        if self.topic_part is not None and not self.topic:
            raise ValueError("提供 topicPart 时必须同时提供 topic")
        return self


class PostCreate(FrontmatterIn):
    slug: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1)
    status: Literal["draft", "published"] = "draft"

    @field_validator("slug")
    @classmethod
    def _check_slug(cls, value: str) -> str:
        if not SLUG_PATTERN.match(value):
            raise ValueError("slug 只能包含小写字母、数字和连字符")
        return value


class PostUpdate(APIModel):
    """局部更新:只改显式传入的字段;expected_version 必填。"""

    expected_version: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, min_length=1, max_length=200)
    date: str | None = None
    updated: str | None = None
    tags: list[str] | None = Field(default=None, min_length=1, max_length=6)
    series: str | None = Field(default=None, min_length=1, max_length=40)
    series_order: int | None = Field(default=None, ge=1)
    topic: str | None = Field(default=None, min_length=1, max_length=120)
    topic_order: int | None = Field(default=None, ge=1, alias="topicOrder")
    topic_part: str | None = Field(
        default=None, min_length=1, max_length=80, alias="topicPart"
    )
    source_url: str | None = Field(
        default=None, min_length=1, max_length=500, alias="sourceUrl"
    )
    visibility: Literal["public", "private"] | None = None
    lang: Literal["ts", "python", "mixed"] | None = None
    demo: DemoMeta | None = None
    content: str | None = Field(default=None, min_length=1)

    _validate_topic = field_validator("topic")(_check_topic_slug)
    _validate_topic_part = field_validator("topic_part")(_check_topic_part)
    _validate_source_url = field_validator("source_url")(_check_http_url)

    @field_validator("date", "updated")
    @classmethod
    def _check_date(cls, value: str | None) -> str | None:
        return None if value is None else _check_date(value)

    @field_validator("tags")
    @classmethod
    def _check_tags(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else _check_tags(value)


class VersionAction(APIModel):
    expected_version: int = Field(ge=1)


class RollbackRequest(VersionAction):
    revision_id: str = Field(min_length=1)


class FrontmatterOut(APIModel):
    title: str
    description: str
    date: str
    updated: str | None = None
    tags: list[str]
    series: str | None = None
    series_order: int | None = Field(default=None, alias="seriesOrder")
    topic: str | None = None
    topic_title: str | None = Field(default=None, alias="topicTitle")
    topic_order: int | None = Field(default=None, alias="topicOrder")
    topic_part: str | None = Field(default=None, alias="topicPart")
    source_url: str | None = Field(default=None, alias="sourceUrl")
    visibility: str = "public"
    draft: bool
    lang: str
    demo: dict[str, Any] | None = None


class PostMetaOut(APIModel):
    slug: str
    frontmatter: FrontmatterOut
    reading_minutes: int = Field(alias="readingMinutes")


class PostOut(PostMetaOut):
    content: str


class AdminPostMetaOut(PostMetaOut):
    version: int
    status: str
    deleted: bool


class AdminPostOut(PostOut):
    version: int
    status: str
    deleted: bool


class TagCountOut(APIModel):
    tag: str
    count: int


class SeriesSummaryOut(APIModel):
    name: str
    posts: list[PostMetaOut]
    latest_date: str = Field(alias="latestDate")


class ArchiveYearOut(APIModel):
    year: str
    posts: list[PostMetaOut]


class AdjacentOut(APIModel):
    newer: PostMetaOut | None
    older: PostMetaOut | None


class PreviewLinkOut(APIModel):
    slug: str
    token: str
    url: str
    expires_at: datetime


class MediaUploadIn(APIModel):
    filename: str = Field(default="image", max_length=255)
    content_type: str = Field(min_length=1, max_length=120)
    content_base64: str = Field(min_length=1)
    alt: str | None = Field(default=None, max_length=200)
    visibility: Literal["public", "private"] = "public"


class MediaOut(APIModel):
    key: str
    url: str
    visibility: str
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    alt: str
    markdown: str


class RevisionOut(APIModel):
    id: str
    version: int
    created_at: datetime
    actor_account_id: str | None
    api_key_id: str | None
    note: str | None
    snapshot: dict[str, Any]


def clean_demo(demo: dict[str, Any] | None) -> dict[str, Any] | None:
    """去掉 demo 里的显式 null(MDX 空值经 YAML 解析会变成 None)。

    历史上导入的文章把 `commit: null` 这类键写进了 JSON 快照,直接回给
    前端会撞上 zod 的 `.optional()`(它只接受缺省,不接受 null)。
    """
    if not demo:
        return None
    cleaned = {key: value for key, value in demo.items() if value is not None}
    return cleaned or None


def _frontmatter(post: Post, *, public: bool = True) -> FrontmatterOut:
    """public=True 时,已归档专题不再出现在 frontmatter,章节按普通文章展示。"""
    topic = post.topic
    hide_topic = topic is not None and public and topic.status == TOPIC_ARCHIVED
    if hide_topic:
        topic = None
    return FrontmatterOut(
        title=post.title,
        description=post.description,
        date=post.published_on.isoformat(),
        updated=post.updated_on.isoformat() if post.updated_on else None,
        tags=[tag.name for tag in post.tags],
        series=post.series.name if post.series else None,
        series_order=post.series_order,
        topic=topic.slug if topic else None,
        topic_title=topic.title if topic else None,
        topic_order=None if hide_topic else post.topic_order,
        topic_part=None if hide_topic else post.topic_part,
        source_url=post.source_url,
        visibility=post.visibility,
        draft=post.status != "published",
        lang=post.lang,
        demo=clean_demo(post.demo),
    )


def post_meta_out(post: Post, *, public: bool = True) -> PostMetaOut:
    return PostMetaOut(
        slug=post.slug,
        frontmatter=_frontmatter(post, public=public),
        reading_minutes=post.reading_minutes,
    )


def post_out(post: Post, *, public: bool = True) -> PostOut:
    return PostOut(
        slug=post.slug,
        frontmatter=_frontmatter(post, public=public),
        reading_minutes=post.reading_minutes,
        content=post.body_mdx,
    )


def admin_post_meta_out(post: Post) -> AdminPostMetaOut:
    return AdminPostMetaOut(
        slug=post.slug,
        frontmatter=_frontmatter(post, public=False),
        reading_minutes=post.reading_minutes,
        version=post.version,
        status=post.status,
        deleted=post.deleted_at is not None,
    )


def admin_post_out(post: Post) -> AdminPostOut:
    return AdminPostOut(
        slug=post.slug,
        frontmatter=_frontmatter(post, public=False),
        reading_minutes=post.reading_minutes,
        content=post.body_mdx,
        version=post.version,
        status=post.status,
        deleted=post.deleted_at is not None,
    )


def tag_count_out(tag: str, count: int) -> TagCountOut:
    return TagCountOut(tag=tag, count=count)


def series_summary_out(
    name: str, posts: list[Post], latest_date: str
) -> SeriesSummaryOut:
    return SeriesSummaryOut(
        name=name,
        posts=[post_meta_out(post) for post in posts],
        latest_date=latest_date,
    )


def archive_year_out(year: str, posts: list[Post]) -> ArchiveYearOut:
    return ArchiveYearOut(year=year, posts=[post_meta_out(post) for post in posts])


def adjacent_out(newer: Post | None, older: Post | None) -> AdjacentOut:
    return AdjacentOut(
        newer=post_meta_out(newer) if newer is not None else None,
        older=post_meta_out(older) if older is not None else None,
    )


def revision_out(revision: PostRevision) -> RevisionOut:
    return RevisionOut(
        id=revision.id,
        version=revision.version,
        created_at=revision.created_at,
        actor_account_id=revision.actor_account_id,
        api_key_id=revision.api_key_id,
        note=revision.note,
        snapshot=revision.snapshot,
    )


def _escape_markdown_alt(value: str) -> str:
    """Markdown 图片说明里的 [] 与反斜杠必须转义,换行压成空格。"""
    text = " ".join(value.split())
    return text.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


def media_out(record: Media, url: str, alt: str | None = None) -> MediaOut:
    label = (alt or record.filename).strip() or record.filename
    escaped = _escape_markdown_alt(label)
    return MediaOut(
        key=record.key,
        url=url,
        visibility=record.visibility,
        filename=record.filename,
        content_type=record.content_type,
        size_bytes=record.size_bytes,
        sha256=record.sha256,
        alt=label,
        markdown=f"![{escaped}]({url})",
    )


def to_date(value: str) -> date:
    return date.fromisoformat(value)
