"""公开只读 API:经 api-gateway 的 /api/blog/* 暴露,匿名可访问。

只返回已发布且未删除的文章;草稿、归档、软删对公众不可见。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, Query, Response

from blog_service.api.deps import DBSession, SettingsDep, StoreDep
from blog_service.schemas import (
    AdjacentOut,
    ArchiveYearOut,
    PostMetaOut,
    PostOut,
    SeriesSummaryOut,
    TagCountOut,
    adjacent_out,
    archive_year_out,
    post_meta_out,
    post_out,
    series_summary_out,
    tag_count_out,
)
from blog_service.schemas_topics import (
    TopicOut,
    TopicSummaryOut,
    topic_out,
    topic_summary_out,
)
from blog_service.services import feed, media, posts, preview, topics

router = APIRouter(prefix="/blog", tags=["blog"])

Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]


@router.get("/preview/posts/{slug}", response_model=PostOut)
async def get_preview_post(
    slug: str,
    token: Annotated[str, Query(min_length=1)],
    session: DBSession,
    settings: SettingsDep,
) -> PostOut:
    """草稿预览:凭管理面签发的 HMAC token 读取任意未删除状态的文章。"""
    preview.verify_preview_token(settings, slug, token)
    post = await posts.require_preview(session, slug)
    return post_out(post)


@router.get("/media/{key:path}", response_class=Response)
async def get_media(
    key: str,
    session: DBSession,
    store: StoreDep,
    if_none_match: Annotated[str | None, Header()] = None,
) -> Response:
    """公开读取图片:长缓存 + ETag,支持 If-None-Match → 304。"""
    record, data = await media.get_image(session, store, key)
    etag = f'"{record.sha256}"'
    headers = {
        "ETag": etag,
        "Cache-Control": "public, max-age=31536000, immutable",
        "X-Content-Type-Options": "nosniff",
    }
    if if_none_match == etag:
        return Response(status_code=304, headers=headers)
    return Response(content=data, media_type=record.content_type, headers=headers)


@router.get("/posts", response_model=list[PostMetaOut])
async def list_posts(
    session: DBSession,
    tag: str | None = None,
    series: str | None = None,
    topic: str | None = None,
    year: int | None = None,
    lang: str | None = None,
    q: str | None = None,
    limit: Limit = 20,
    offset: Offset = 0,
) -> list[PostMetaOut]:
    rows = await posts.list_published(
        session,
        tag=tag,
        series=series,
        topic=topic,
        year=year,
        lang=lang,
        query=q,
        limit=limit,
        offset=offset,
    )
    return [post_meta_out(post) for post in rows]


@router.get("/posts/{slug}", response_model=PostOut)
async def get_post(slug: str, session: DBSession) -> PostOut:
    post = await posts.require_published(session, slug)
    return post_out(post)


@router.get("/posts/{slug}/adjacent", response_model=AdjacentOut)
async def get_adjacent(slug: str, session: DBSession) -> AdjacentOut:
    newer, older = await posts.adjacent(session, slug)
    return adjacent_out(newer, older)


@router.get("/tags", response_model=list[TagCountOut])
async def list_tags(session: DBSession) -> list[TagCountOut]:
    return [
        tag_count_out(name, count) for name, count in await posts.list_tags(session)
    ]


@router.get("/tags/{tag}/posts", response_model=list[PostMetaOut])
async def list_posts_by_tag(tag: str, session: DBSession) -> list[PostMetaOut]:
    rows = await posts.posts_by_tag(session, tag)
    return [post_meta_out(post) for post in rows]


@router.get("/series", response_model=list[SeriesSummaryOut])
async def list_series(session: DBSession) -> list[SeriesSummaryOut]:
    return [
        series_summary_out(name, rows, latest_date)
        for name, rows, latest_date in await posts.list_series(session)
    ]


@router.get("/series/{name}/posts", response_model=list[PostMetaOut])
async def list_posts_by_series(name: str, session: DBSession) -> list[PostMetaOut]:
    rows = await posts.posts_by_series(session, name)
    return [post_meta_out(post) for post in rows]


@router.get("/archive", response_model=list[ArchiveYearOut])
async def list_archive(session: DBSession) -> list[ArchiveYearOut]:
    return [
        archive_year_out(year, rows) for year, rows in await posts.list_archive(session)
    ]


@router.get("/topics", response_model=list[TopicSummaryOut])
async def list_topics(
    session: DBSession, settings: SettingsDep
) -> list[TopicSummaryOut]:
    rows = await topics.list_public_topics(session)
    return [
        topic_summary_out(
            topic,
            cover_url=topics.cover_url(settings, topic),
            post_count=count,
            latest_date=latest,
        )
        for topic, count, latest in rows
    ]


@router.get("/topics/{slug}", response_model=TopicOut)
async def get_topic(slug: str, session: DBSession, settings: SettingsDep) -> TopicOut:
    topic = await topics.get_public_topic(session, slug)
    chapters = await topics.topic_chapters(session, topic.id)
    return topic_out(
        topic,
        cover_url=topics.cover_url(settings, topic),
        parts=topics.group_parts(chapters),
    )


@router.get("/topics/{slug}/posts", response_model=list[PostMetaOut])
async def list_posts_by_topic(slug: str, session: DBSession) -> list[PostMetaOut]:
    topic = await topics.get_public_topic(session, slug)
    chapters = await topics.topic_chapters(session, topic.id)
    return [post_meta_out(post) for post in chapters]


@router.get("/feed.xml", response_class=Response)
async def get_feed(session: DBSession, settings: SettingsDep) -> Response:
    rows = await posts.list_published(session, limit=1000)
    body = feed.render_feed(
        rows,
        site_url=settings.site_url,
        site_title=settings.site_title,
        site_description=settings.site_description,
        language=settings.site_language,
    )
    return Response(content=body, media_type="application/rss+xml")
