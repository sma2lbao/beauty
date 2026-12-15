"""登录后只读 API:由 api-gateway 校验会话后带内部密钥与账号头调用。

- public + private 的已发布内容,草稿/归档仍只在管理端可见;
- 专题可见性与章节可见性沿用公共查询的同一套规则;
- 响应由网关强制 private/no-store,这里只负责返回内容。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Response

from blog_service.api.deps import (
    DBSession,
    SettingsDep,
    StoreDep,
    get_account_id,
    require_internal_secret,
)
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
from blog_service.services import feed, media, posts, topics

router = APIRouter(
    prefix="/blog/private",
    tags=["blog-private"],
    dependencies=[Depends(require_internal_secret), Depends(get_account_id)],
)

Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]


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
        include_private=True,
    )
    return [post_meta_out(post) for post in rows]


@router.get("/posts/{slug}", response_model=PostOut)
async def get_post(slug: str, session: DBSession) -> PostOut:
    post = await posts.require_published(session, slug, include_private=True)
    return post_out(post)


@router.get("/posts/{slug}/adjacent", response_model=AdjacentOut)
async def get_adjacent(slug: str, session: DBSession) -> AdjacentOut:
    newer, older = await posts.adjacent(session, slug, include_private=True)
    return adjacent_out(newer, older)


@router.get("/tags", response_model=list[TagCountOut])
async def list_tags(session: DBSession) -> list[TagCountOut]:
    return [
        tag_count_out(name, count)
        for name, count in await posts.list_tags(session, include_private=True)
    ]


@router.get("/tags/{tag}/posts", response_model=list[PostMetaOut])
async def list_posts_by_tag(tag: str, session: DBSession) -> list[PostMetaOut]:
    rows = await posts.posts_by_tag(session, tag, include_private=True)
    return [post_meta_out(post) for post in rows]


@router.get("/series", response_model=list[SeriesSummaryOut])
async def list_series(session: DBSession) -> list[SeriesSummaryOut]:
    return [
        series_summary_out(name, rows, latest_date)
        for name, rows, latest_date in await posts.list_series(
            session, include_private=True
        )
    ]


@router.get("/series/{name}/posts", response_model=list[PostMetaOut])
async def list_posts_by_series(name: str, session: DBSession) -> list[PostMetaOut]:
    rows = await posts.posts_by_series(session, name, include_private=True)
    return [post_meta_out(post) for post in rows]


@router.get("/archive", response_model=list[ArchiveYearOut])
async def list_archive(session: DBSession) -> list[ArchiveYearOut]:
    return [
        archive_year_out(year, rows)
        for year, rows in await posts.list_archive(session, include_private=True)
    ]


@router.get("/topics", response_model=list[TopicSummaryOut])
async def list_topics(
    session: DBSession, settings: SettingsDep
) -> list[TopicSummaryOut]:
    rows = await topics.list_public_topics(session, include_private=True)
    return [
        topic_summary_out(
            topic,
            cover_url=topics.private_cover_url(settings, topic),
            post_count=count,
            latest_date=latest,
        )
        for topic, count, latest in rows
    ]


@router.get("/topics/{slug}", response_model=TopicOut)
async def get_topic(slug: str, session: DBSession, settings: SettingsDep) -> TopicOut:
    topic = await topics.get_public_topic(session, slug, include_private=True)
    chapters = await topics.topic_chapters(session, topic.id, include_private=True)
    return topic_out(
        topic,
        cover_url=topics.private_cover_url(settings, topic),
        parts=topics.group_parts(chapters),
    )


@router.get("/topics/{slug}/posts", response_model=list[PostMetaOut])
async def list_posts_by_topic(slug: str, session: DBSession) -> list[PostMetaOut]:
    topic = await topics.get_public_topic(session, slug, include_private=True)
    chapters = await topics.topic_chapters(session, topic.id, include_private=True)
    return [post_meta_out(post) for post in chapters]


@router.get("/media/{key:path}", response_class=Response)
async def get_media(
    key: str,
    session: DBSession,
    store: StoreDep,
    if_none_match: Annotated[str | None, Header()] = None,
) -> Response:
    record, data = await media.get_image(session, store, key, include_private=True)
    etag = f'"{record.sha256}"'
    headers = {
        "ETag": etag,
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    }
    if if_none_match == etag:
        return Response(status_code=304, headers=headers)
    return Response(content=data, media_type=record.content_type, headers=headers)


@router.get("/feed.xml", response_class=Response)
async def get_feed(session: DBSession, settings: SettingsDep) -> Response:
    rows = await posts.list_published(session, limit=1000, include_private=True)
    body = feed.render_feed(
        rows,
        site_url=settings.site_url,
        site_title=settings.site_title,
        site_description=settings.site_description,
        language=settings.site_language,
    )
    return Response(
        content=body,
        media_type="application/rss+xml",
        headers={"Cache-Control": "private, no-store"},
    )
