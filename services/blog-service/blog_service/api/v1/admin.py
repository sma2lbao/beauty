"""管理写 API:只允许 api-gateway / 内部调用方访问。

双重门槛:

1. `X-Internal-Secret` 必须匹配 `BLOG__INTERNAL_SECRET`(common 中间件);
2. `X-Account-Id` 必须存在(网关已用它完成 API Key/OAuth 认证与管理员角色鉴权)。

写并发用 `expected_version` 乐观锁,失败 409 `blog.version_conflict`。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Query, status

from blog_service.api.deps import (
    AccountId,
    ApiKeyId,
    DBSession,
    InternalAuth,
    SettingsDep,
    StoreDep,
)
from blog_service.repositories import TopicRepository
from blog_service.schemas import (
    AdminPostMetaOut,
    AdminPostOut,
    MediaOut,
    MediaUploadIn,
    PostCreate,
    PostUpdate,
    PreviewLinkOut,
    RevisionOut,
    RollbackRequest,
    VersionAction,
    admin_post_meta_out,
    admin_post_out,
    media_out,
    revision_out,
)
from blog_service.schemas_topics import (
    AdminTopicOut,
    AdminTopicSummaryOut,
    TopicCreate,
    TopicUpdate,
    admin_topic_out,
    admin_topic_summary_out,
)
from blog_service.services import (
    editorial,
    media,
    posts,
    preview,
    topic_editorial,
    topics,
)

router = APIRouter(prefix="/blog/admin", tags=["blog-admin"])

StatusFilter = Annotated[str, Query(pattern="^(draft|published|archived)$")]


@router.get("/posts", response_model=list[AdminPostMetaOut])
async def list_posts(
    session: DBSession,
    _: InternalAuth,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    include_deleted: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[AdminPostMetaOut]:
    rows = await posts.list_admin(
        session,
        status=status_filter,
        include_deleted=include_deleted,
        limit=limit,
        offset=offset,
    )
    return [admin_post_meta_out(post) for post in rows]


@router.get("/posts/{slug}", response_model=AdminPostOut)
async def get_post(slug: str, session: DBSession, _: InternalAuth) -> AdminPostOut:
    post = await posts.get_admin(session, slug)
    return admin_post_out(post)


@router.post("/posts/{slug}/preview-link", response_model=PreviewLinkOut)
async def create_preview_link(
    slug: str, session: DBSession, settings: SettingsDep, _: InternalAuth
) -> PreviewLinkOut:
    """签发草稿预览链接(HMAC token,默认 24h);文章软删后签不出。"""
    await posts.require_preview(session, slug)
    token, expires_at = preview.issue_preview_token(settings, slug)
    url = f"{settings.site_url.rstrip('/')}/posts/{slug}?preview={token}"
    return PreviewLinkOut(
        slug=slug,
        token=token,
        url=url,
        expires_at=datetime.fromtimestamp(expires_at, tz=UTC),
    )


@router.post("/media", response_model=MediaOut, status_code=status.HTTP_201_CREATED)
async def upload_media(
    data: MediaUploadIn,
    session: DBSession,
    settings: SettingsDep,
    store: StoreDep,
    _: InternalAuth,
    account_id: AccountId,
) -> MediaOut:
    """上传图片(Base64 JSON);元数据入库、二进制落对象存储。"""
    record = await media.upload_image(
        session,
        store,
        settings,
        account_id=account_id,
        filename=data.filename,
        content_type=data.content_type,
        content_base64=data.content_base64,
        visibility=data.visibility,
    )
    return media_out(record, media.url_for(settings, record), alt=data.alt)


@router.post("/posts", response_model=AdminPostOut, status_code=status.HTTP_201_CREATED)
async def create_post(
    data: PostCreate,
    session: DBSession,
    _: InternalAuth,
    account_id: AccountId,
    api_key_id: ApiKeyId,
) -> AdminPostOut:
    post = await editorial.create_post(
        session, account_id=account_id, api_key_id=api_key_id, data=data
    )
    return admin_post_out(post)


@router.patch("/posts/{slug}", response_model=AdminPostOut)
async def update_post(
    slug: str,
    data: PostUpdate,
    session: DBSession,
    _: InternalAuth,
    account_id: AccountId,
    api_key_id: ApiKeyId,
) -> AdminPostOut:
    post = await editorial.update_post(
        session, slug, data, account_id=account_id, api_key_id=api_key_id
    )
    return admin_post_out(post)


@router.post("/posts/{slug}/publish", response_model=AdminPostOut)
async def publish_post(
    slug: str,
    body: VersionAction,
    session: DBSession,
    _: InternalAuth,
    account_id: AccountId,
    api_key_id: ApiKeyId,
) -> AdminPostOut:
    post = await editorial.publish_post(
        session,
        slug,
        expected_version=body.expected_version,
        account_id=account_id,
        api_key_id=api_key_id,
    )
    return admin_post_out(post)


@router.post("/posts/{slug}/unpublish", response_model=AdminPostOut)
async def unpublish_post(
    slug: str,
    body: VersionAction,
    session: DBSession,
    _: InternalAuth,
    account_id: AccountId,
    api_key_id: ApiKeyId,
) -> AdminPostOut:
    post = await editorial.unpublish_post(
        session,
        slug,
        expected_version=body.expected_version,
        account_id=account_id,
        api_key_id=api_key_id,
    )
    return admin_post_out(post)


@router.post("/posts/{slug}/archive", response_model=AdminPostOut)
async def archive_post(
    slug: str,
    body: VersionAction,
    session: DBSession,
    _: InternalAuth,
    account_id: AccountId,
    api_key_id: ApiKeyId,
) -> AdminPostOut:
    post = await editorial.archive_post(
        session,
        slug,
        expected_version=body.expected_version,
        account_id=account_id,
        api_key_id=api_key_id,
    )
    return admin_post_out(post)


@router.post("/posts/{slug}/delete", response_model=AdminPostOut)
async def delete_post(
    slug: str,
    body: VersionAction,
    session: DBSession,
    _: InternalAuth,
    account_id: AccountId,
    api_key_id: ApiKeyId,
) -> AdminPostOut:
    post = await editorial.delete_post(
        session,
        slug,
        expected_version=body.expected_version,
        account_id=account_id,
        api_key_id=api_key_id,
    )
    return admin_post_out(post)


@router.post("/posts/{slug}/restore", response_model=AdminPostOut)
async def restore_post(
    slug: str,
    body: VersionAction,
    session: DBSession,
    _: InternalAuth,
    account_id: AccountId,
    api_key_id: ApiKeyId,
) -> AdminPostOut:
    post = await editorial.restore_post(
        session,
        slug,
        expected_version=body.expected_version,
        account_id=account_id,
        api_key_id=api_key_id,
    )
    return admin_post_out(post)


@router.post("/posts/{slug}/rollback", response_model=AdminPostOut)
async def rollback_post(
    slug: str,
    body: RollbackRequest,
    session: DBSession,
    _: InternalAuth,
    account_id: AccountId,
    api_key_id: ApiKeyId,
) -> AdminPostOut:
    post = await editorial.rollback_post(
        session,
        slug,
        revision_id=body.revision_id,
        expected_version=body.expected_version,
        account_id=account_id,
        api_key_id=api_key_id,
    )
    return admin_post_out(post)


@router.get("/posts/{slug}/revisions", response_model=list[RevisionOut])
async def list_revisions(
    slug: str, session: DBSession, _: InternalAuth
) -> list[RevisionOut]:
    rows = await editorial.list_revisions(session, slug)
    return [revision_out(revision) for revision in rows]


@router.get("/topics", response_model=list[AdminTopicSummaryOut])
async def list_topics(
    session: DBSession,
    _: InternalAuth,
    settings: SettingsDep,
    status_filter: Annotated[
        str | None,
        Query(alias="status", pattern="^(ongoing|completed|archived)$"),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[AdminTopicSummaryOut]:
    rows = await topics.list_admin_topics(
        session, status=status_filter, limit=limit, offset=offset
    )
    stats = await topics.published_chapter_stats(session)
    result: list[AdminTopicSummaryOut] = []
    for topic in rows:
        count, latest = stats.get(topic.id, (0, None))
        result.append(
            admin_topic_summary_out(
                topic,
                cover_url=topics.cover_url(settings, topic),
                post_count=count,
                latest_date=latest,
            )
        )
    return result


@router.get("/topics/{slug}", response_model=AdminTopicOut)
async def get_topic(
    slug: str, session: DBSession, settings: SettingsDep, _: InternalAuth
) -> AdminTopicOut:
    topic = await TopicRepository(session).require_by_slug(slug)
    chapters = await topics.topic_chapters(session, topic.id)
    return admin_topic_out(
        topic,
        cover_url=topics.cover_url(settings, topic),
        parts=topics.group_parts(chapters),
    )


@router.post(
    "/topics", response_model=AdminTopicOut, status_code=status.HTTP_201_CREATED
)
async def create_topic(
    data: TopicCreate,
    session: DBSession,
    settings: SettingsDep,
    _: InternalAuth,
    account_id: AccountId,
) -> AdminTopicOut:
    topic = await topic_editorial.create_topic(
        session, account_id=account_id, data=data
    )
    return admin_topic_out(
        topic,
        cover_url=topics.cover_url(settings, topic),
        parts=[],
    )


@router.patch("/topics/{slug}", response_model=AdminTopicOut)
async def update_topic(
    slug: str,
    data: TopicUpdate,
    session: DBSession,
    settings: SettingsDep,
    _: InternalAuth,
    account_id: AccountId,
) -> AdminTopicOut:
    topic = await topic_editorial.update_topic(
        session, slug, data, account_id=account_id
    )
    chapters = await topics.topic_chapters(session, topic.id)
    return admin_topic_out(
        topic,
        cover_url=topics.cover_url(settings, topic),
        parts=topics.group_parts(chapters),
    )
