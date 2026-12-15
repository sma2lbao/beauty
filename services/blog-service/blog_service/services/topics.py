"""专题(书)的公开查询、章节目录分组,以及文章写侧的 topic 解析。

专题与系列的区别:系列只是「名字 + 顺序」的扁平分组;专题是一等实体,
带导读、分篇、来源与许可,章节仍是普通文章(公开、可被标签/归档/RSS 收录)。
"""

from __future__ import annotations

from common.errors import ConflictError, NotFoundError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from blog_service.core.config import Settings
from blog_service.models.blog import (
    PUBLISHED,
    TOPIC_ARCHIVED,
    VISIBILITY_PUBLIC,
    Post,
    Topic,
)
from blog_service.repositories import TopicRepository
from blog_service.services import media


def cover_url(settings: Settings, topic: Topic) -> str | None:
    """专题封面:复用图片媒体的公开地址;没有封面返回 None。"""
    return media.public_url(settings, topic.cover_key) if topic.cover_key else None


def private_cover_url(settings: Settings, topic: Topic) -> str | None:
    """登录后专题封面:统一走博客同源私有媒体代理。"""
    if not topic.cover_key:
        return None
    return f"{settings.site_url.rstrip('/')}/api/media/{topic.cover_key}"


def chapter_sort_key(post: Post) -> tuple[int, str, str]:
    return (
        post.topic_order if post.topic_order is not None else 0,
        post.published_on.isoformat(),
        post.slug,
    )


def group_parts(posts: list[Post]) -> list[tuple[str | None, list[Post]]]:
    """按 topic_part 分组:组序按组内最小章节序,组内按章节序。

    未标注 topic_part 的章节归入 name=None 的无标题分组。
    """
    ordered = sorted(posts, key=chapter_sort_key)
    groups: dict[str | None, list[Post]] = {}
    for post in ordered:
        groups.setdefault(post.topic_part, []).append(post)
    names = sorted(groups, key=lambda name: chapter_sort_key(groups[name][0]))
    return [(name, groups[name]) for name in names]


async def topic_chapters(
    session: AsyncSession, topic_id: str, *, include_private: bool = False
) -> list[Post]:
    criteria = [
        Post.topic_id == topic_id,
        Post.status == PUBLISHED,
        Post.deleted_at.is_(None),
    ]
    if not include_private:
        criteria.append(Post.visibility == VISIBILITY_PUBLIC)
    rows = await session.scalars(
        select(Post)
        .where(*criteria)
        .order_by(Post.topic_order, Post.published_on, Post.slug)
    )
    return list(rows)


async def published_chapter_stats(
    session: AsyncSession,
    *,
    include_private: bool = False,
) -> dict[str, tuple[int, str]]:
    """topic_id -> (已发布章节数, 最新章节日期 ISO)。"""
    criteria = [
        Post.topic_id.is_not(None),
        Post.status == PUBLISHED,
        Post.deleted_at.is_(None),
    ]
    if not include_private:
        criteria.append(Post.visibility == VISIBILITY_PUBLIC)
    rows = await session.scalars(select(Post).where(*criteria))
    stats: dict[str, tuple[int, str]] = {}
    for post in rows:
        iso = post.published_on.isoformat()
        count, latest = stats.get(post.topic_id, (0, iso))
        stats[post.topic_id] = (count + 1, max(latest, iso))
    return stats


async def list_public_topics(
    session: AsyncSession,
    *,
    include_private: bool = False,
) -> list[tuple[Topic, int, str | None]]:
    """连载中/已完成的专题 + 章节统计;sort_order 升序、最新章节日期降序。"""
    stats = await published_chapter_stats(session, include_private=include_private)
    criteria = [Topic.status != TOPIC_ARCHIVED]
    if not include_private:
        criteria.append(Topic.visibility == VISIBILITY_PUBLIC)
    topics = list(
        await session.scalars(
            select(Topic).where(*criteria).order_by(Topic.sort_order, Topic.created_at)
        )
    )
    result = [(topic, *stats.get(topic.id, (0, None))) for topic in topics]
    result.sort(key=lambda item: item[2] or "", reverse=True)
    result.sort(key=lambda item: item[0].sort_order)
    return result


async def get_public_topic(
    session: AsyncSession, slug: str, *, include_private: bool = False
) -> Topic:
    criteria = [Topic.slug == slug, Topic.status != TOPIC_ARCHIVED]
    if not include_private:
        criteria.append(Topic.visibility == VISIBILITY_PUBLIC)
    topic = await session.scalar(select(Topic).where(*criteria))
    if topic is None:
        raise NotFoundError(
            "blog.topic_not_found",
            f"专题不存在或已归档:{slug}",
            details={"slug": slug},
        )
    return topic


async def list_admin_topics(
    session: AsyncSession,
    *,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Topic]:
    criteria = [] if status is None else [Topic.status == status]
    statement = (
        select(Topic)
        .where(*criteria)
        .order_by(Topic.sort_order, Topic.created_at)
        .offset(offset)
        .limit(limit)
    )
    return list(await session.scalars(statement))


async def find_topic(session: AsyncSession, slug: str | None) -> Topic | None:
    if not slug:
        return None
    return await TopicRepository(session).get_by_slug(slug)


async def resolve_topic(session: AsyncSession, slug: str | None) -> Topic | None:
    """写文章时解析专题;引用了不存在的专题按 409 拒绝(不自动建专题)。"""
    if not slug:
        return None
    topic = await find_topic(session, slug)
    if topic is None:
        raise ConflictError(
            "blog.topic_not_found",
            f"专题不存在:{slug}",
            details={"topic": slug},
        )
    return topic


def apply_topic_fields(
    post: Post,
    topic: Topic | None,
    order: int | None,
    part: str | None,
    source_url: str | None,
) -> None:
    """把专题归属一次性写进文章;topic 为空时顺序/分部一并清空。"""
    post.topic = topic
    post.source_url = source_url
    if topic is None:
        post.topic_order = None
        post.topic_part = None
    else:
        post.topic_order = order
        post.topic_part = part


def validate_topic_fields(post: Post) -> None:
    issues: list[str] = []
    if post.topic is None:
        if post.topic_order is not None:
            issues.append("提供 topicOrder 时必须同时提供 topic")
        if post.topic_part is not None:
            issues.append("提供 topicPart 时必须同时提供 topic")
    elif post.topic_order is None:
        issues.append("文章属于专题时必须提供 topicOrder")
    if issues:
        raise ConflictError(
            "blog.topic_fields_invalid",
            "专题字段不完整:" + "; ".join(issues),
            details={"issues": issues},
        )
