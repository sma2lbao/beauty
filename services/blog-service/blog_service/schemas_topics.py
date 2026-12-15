"""专题的 API 数据契约与输出转换。

从 schemas.py 拆出,保证单文件不超过 Python 体量 ratchet(500 行);
文章 frontmatter 里的 topic 字段仍在 schemas.py(属于文章契约)。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, field_validator

from blog_service.models.blog import Post, Topic
from blog_service.schemas import (
    SLUG_PATTERN,
    APIModel,
    PostMetaOut,
    _check_http_url,
    post_meta_out,
)


class TopicSource(APIModel):
    """转载/翻译来源与许可(专题级)。"""

    title: str | None = Field(default=None, max_length=200)
    url: str | None = Field(default=None, max_length=500)
    author: str | None = Field(default=None, max_length=200)
    license: str | None = Field(default=None, max_length=80)
    license_url: str | None = Field(default=None, max_length=500, alias="licenseUrl")
    repo: str | None = Field(default=None, max_length=500)

    _validate_urls = field_validator("url", "license_url")(_check_http_url)


class TopicCreate(APIModel):
    """专题创建契约;slug 建后不可改。"""

    slug: str = Field(min_length=1, max_length=120)
    title: str = Field(min_length=1, max_length=80)
    subtitle: str | None = Field(default=None, max_length=160)
    description: str = Field(min_length=1, max_length=200)
    intro: str | None = Field(default=None, max_length=50000)
    cover_key: str | None = Field(default=None, max_length=200, alias="coverKey")
    status: Literal["ongoing", "completed", "archived"] = "ongoing"
    visibility: Literal["public", "private"] = "public"
    kind: Literal["original", "translation", "reprint"] = "original"
    lang: Literal["ts", "python", "mixed"] = "mixed"
    source: TopicSource | None = None
    sort_order: int = Field(default=0, alias="sortOrder")

    @field_validator("slug")
    @classmethod
    def _check_slug(cls, value: str) -> str:
        if not SLUG_PATTERN.match(value):
            raise ValueError("slug 只能包含小写字母、数字和连字符")
        return value


class TopicUpdate(APIModel):
    """专题局部更新;expected_version 必填,status 也在这里改。"""

    expected_version: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=80)
    subtitle: str | None = Field(default=None, max_length=160)
    description: str | None = Field(default=None, min_length=1, max_length=200)
    intro: str | None = Field(default=None, max_length=50000)
    cover_key: str | None = Field(default=None, max_length=200, alias="coverKey")
    status: Literal["ongoing", "completed", "archived"] | None = None
    visibility: Literal["public", "private"] | None = None
    kind: Literal["original", "translation", "reprint"] | None = None
    lang: Literal["ts", "python", "mixed"] | None = None
    source: TopicSource | None = None
    sort_order: int | None = Field(default=None, alias="sortOrder")


class TopicSummaryOut(APIModel):
    slug: str
    title: str
    subtitle: str | None = None
    description: str
    status: str
    visibility: str = "public"
    kind: str
    lang: str
    cover_url: str | None = Field(default=None, alias="coverUrl")
    post_count: int = Field(alias="postCount")
    latest_date: str | None = Field(default=None, alias="latestDate")
    source: TopicSource | None = None


class TopicPartOut(APIModel):
    name: str | None
    posts: list[PostMetaOut]


class TopicOut(TopicSummaryOut):
    intro: str
    parts: list[TopicPartOut]


class AdminTopicSummaryOut(TopicSummaryOut):
    version: int


class AdminTopicOut(TopicOut):
    version: int


def clean_topic_source(source: TopicSource | None) -> dict[str, Any] | None:
    """写入前去掉空值,避免把 `license: ""` 这类键存进 JSON。"""
    if source is None:
        return None
    data = source.model_dump(exclude_none=True)
    return {key: value for key, value in data.items() if value != ""} or None


def _topic_source_out(source: dict[str, Any] | None) -> TopicSource | None:
    if not source:
        return None
    cleaned = {key: value for key, value in source.items() if value not in (None, "")}
    return TopicSource(**cleaned) if cleaned else None


def _topic_base_fields(
    topic: Topic,
    *,
    cover_url: str | None,
    post_count: int,
    latest_date: str | None,
) -> dict[str, Any]:
    return {
        "slug": topic.slug,
        "title": topic.title,
        "subtitle": topic.subtitle,
        "description": topic.description,
        "status": topic.status,
        "visibility": topic.visibility,
        "kind": topic.kind,
        "lang": topic.lang,
        "cover_url": cover_url,
        "post_count": post_count,
        "latest_date": latest_date,
        "source": _topic_source_out(topic.source),
    }


def _latest_date(posts: list[Post]) -> str | None:
    latest = max((post.published_on for post in posts), default=None)
    return latest.isoformat() if latest is not None else None


def _parts_out(parts: list[tuple[str | None, list[Post]]]) -> list[TopicPartOut]:
    return [
        TopicPartOut(name=name, posts=[post_meta_out(post) for post in posts])
        for name, posts in parts
    ]


def _chapters(parts: list[tuple[str | None, list[Post]]]) -> list[Post]:
    return [post for _, posts in parts for post in posts]


def topic_summary_out(
    topic: Topic,
    *,
    cover_url: str | None,
    post_count: int,
    latest_date: str | None,
) -> TopicSummaryOut:
    return TopicSummaryOut(
        **_topic_base_fields(
            topic,
            cover_url=cover_url,
            post_count=post_count,
            latest_date=latest_date,
        )
    )


def topic_out(
    topic: Topic,
    *,
    cover_url: str | None,
    parts: list[tuple[str | None, list[Post]]],
) -> TopicOut:
    chapters = _chapters(parts)
    return TopicOut(
        **_topic_base_fields(
            topic,
            cover_url=cover_url,
            post_count=len(chapters),
            latest_date=_latest_date(chapters),
        ),
        intro=topic.intro_mdx,
        parts=_parts_out(parts),
    )


def admin_topic_summary_out(
    topic: Topic,
    *,
    cover_url: str | None,
    post_count: int,
    latest_date: str | None,
) -> AdminTopicSummaryOut:
    return AdminTopicSummaryOut(
        **_topic_base_fields(
            topic,
            cover_url=cover_url,
            post_count=post_count,
            latest_date=latest_date,
        ),
        version=topic.version,
    )


def admin_topic_out(
    topic: Topic,
    *,
    cover_url: str | None,
    parts: list[tuple[str | None, list[Post]]],
) -> AdminTopicOut:
    chapters = _chapters(parts)
    return AdminTopicOut(
        **_topic_base_fields(
            topic,
            cover_url=cover_url,
            post_count=len(chapters),
            latest_date=_latest_date(chapters),
        ),
        intro=topic.intro_mdx,
        parts=_parts_out(parts),
        version=topic.version,
    )
