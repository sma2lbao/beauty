"""公开读模型查询:列表/详情/相邻/标签/系列/归档/管理列表。

所有公开查询只返回 status=published 且未软删的文章;排序统一按
published_on 倒序(同日按 created_at 倒序),保证列表稳定。
"""

from __future__ import annotations

from datetime import date

from common.errors import NotFoundError
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from blog_service.models.blog import (
    PUBLISHED,
    VISIBILITY_PUBLIC,
    Post,
    Series,
    Tag,
    Topic,
)
from blog_service.repositories import PostRepository


def _published_criteria(include_private: bool = False) -> list:
    criteria = [Post.status == PUBLISHED, Post.deleted_at.is_(None)]
    if not include_private:
        criteria.extend(
            [
                Post.visibility == VISIBILITY_PUBLIC,
                or_(
                    Post.topic_id.is_(None),
                    Post.topic.has(Topic.visibility == VISIBILITY_PUBLIC),
                ),
            ]
        )
    return criteria


async def list_published(
    session: AsyncSession,
    *,
    tag: str | None = None,
    series: str | None = None,
    topic: str | None = None,
    year: int | None = None,
    lang: str | None = None,
    query: str | None = None,
    limit: int = 100,
    offset: int = 0,
    include_private: bool = False,
) -> list[Post]:
    """公开文章列表(支持标签/系列/专题/年份/语言/关键词过滤)。"""
    criteria = _published_criteria(include_private)
    if tag:
        criteria.append(Post.tags.any(Tag.name == tag))
    if series:
        criteria.append(Post.series.has(Series.name == series))
    if topic:
        criteria.append(Post.topic.has(Topic.slug == topic))
    if year is not None:
        criteria.append(Post.published_on >= date(year, 1, 1))
        criteria.append(Post.published_on <= date(year, 12, 31))
    if lang:
        criteria.append(Post.lang == lang)
    if query:
        pattern = f"%{query.strip()}%"
        criteria.append(or_(Post.title.ilike(pattern), Post.description.ilike(pattern)))
    statement = (
        select(Post)
        .where(*criteria)
        .order_by(Post.published_on.desc(), Post.created_at.desc())
        .offset(offset)
        .limit(limit)
    )
    return list(await session.scalars(statement))


async def get_published(
    session: AsyncSession, slug: str, *, include_private: bool = False
) -> Post | None:
    return await session.scalar(
        select(Post).where(Post.slug == slug, *_published_criteria(include_private))
    )


async def require_published(
    session: AsyncSession, slug: str, *, include_private: bool = False
) -> Post:
    post = await get_published(session, slug, include_private=include_private)
    if post is None:
        raise NotFoundError(
            "blog.post_not_found",
            f"文章不存在或未发布:{slug}",
            details={"slug": slug},
        )
    return post


async def require_preview(session: AsyncSession, slug: str) -> Post:
    """预览读取:任意状态(草稿/归档),但不返回已软删的文章。"""
    post = await PostRepository(session).get_by_slug(slug)
    if post is None:
        raise NotFoundError(
            "blog.post_not_found", f"文章不存在:{slug}", details={"slug": slug}
        )
    return post


async def get_admin(session: AsyncSession, slug: str) -> Post:
    """管理端读取:含草稿/归档/软删。"""
    post = await PostRepository(session).get_by_slug(slug, include_deleted=True)
    if post is None:
        raise NotFoundError(
            "blog.post_not_found", f"文章不存在:{slug}", details={"slug": slug}
        )
    return post


async def adjacent(
    session: AsyncSession, slug: str, *, include_private: bool = False
) -> tuple[Post | None, Post | None]:
    """返回 (newer, older):newer 比当前文章更新,older 更旧。"""
    await require_published(session, slug, include_private=include_private)
    posts = await list_published(session, limit=1000, include_private=include_private)
    for index, post in enumerate(posts):
        if post.slug == slug:
            newer = posts[index - 1] if index > 0 else None
            older = posts[index + 1] if index + 1 < len(posts) else None
            return newer, older
    return None, None


async def list_tags(
    session: AsyncSession, *, include_private: bool = False
) -> list[tuple[str, int]]:
    posts = await list_published(session, limit=1000, include_private=include_private)
    counts: dict[str, int] = {}
    for post in posts:
        for tag in post.tags:
            counts[tag.name] = counts.get(tag.name, 0) + 1
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))


async def posts_by_tag(
    session: AsyncSession, tag: str, *, include_private: bool = False
) -> list[Post]:
    return await list_published(
        session, tag=tag, limit=1000, include_private=include_private
    )


async def list_series(
    session: AsyncSession,
    *,
    include_private: bool = False,
) -> list[tuple[str, list[Post], str]]:
    """返回 [(系列名, 按 seriesOrder 排序的文章, 最新日期 ISO)]。"""
    posts = await list_published(session, limit=1000, include_private=include_private)
    grouped: dict[str, list[Post]] = {}
    for post in posts:
        if post.series is not None:
            grouped.setdefault(post.series.name, []).append(post)
    result: list[tuple[str, list[Post], str]] = []
    for name, items in grouped.items():
        items.sort(
            key=lambda post: (
                post.series_order if post.series_order is not None else 0,
                post.published_on,
            )
        )
        latest = max(post.published_on for post in items).isoformat()
        result.append((name, items, latest))
    result.sort(key=lambda entry: entry[2], reverse=True)
    return result


async def posts_by_series(
    session: AsyncSession, name: str, *, include_private: bool = False
) -> list[Post]:
    series = await session.scalar(select(Series).where(Series.name == name))
    if series is None:
        return []
    rows = await session.scalars(
        select(Post)
        .where(
            Post.series_id == series.id,
            *_published_criteria(include_private),
        )
        .order_by(Post.series_order, Post.published_on)
    )
    return list(rows)


async def list_archive(
    session: AsyncSession, *, include_private: bool = False
) -> list[tuple[str, list[Post]]]:
    posts = await list_published(session, limit=1000, include_private=include_private)
    grouped: dict[str, list[Post]] = {}
    for post in posts:
        grouped.setdefault(str(post.published_on.year), []).append(post)
    return sorted(grouped.items(), key=lambda item: item[0], reverse=True)


async def list_admin(
    session: AsyncSession,
    *,
    status: str | None = None,
    include_deleted: bool = False,
    limit: int = 100,
    offset: int = 0,
) -> list[Post]:
    criteria = []
    if status:
        criteria.append(Post.status == status)
    if not include_deleted:
        criteria.append(Post.deleted_at.is_(None))
    statement = (
        select(Post)
        .where(*criteria)
        .order_by(Post.published_on.desc(), Post.created_at.desc())
        .offset(offset)
        .limit(limit)
    )
    return list(await session.scalars(statement))
