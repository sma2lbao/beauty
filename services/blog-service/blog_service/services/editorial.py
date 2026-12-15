"""文章写操作:创建/更新/发布/下线/归档/软删/恢复/回滚。

约定:

- **每次成功写入都落一条修订快照**并让 version+1;
- 调用方负责事务(get_session 的 session_scope 提交)——写库与 outbox 事件
  因此同事务生效,不会出现"状态改了事件丢了";
- 并发写靠 Post.version 的 version_id_col:过期修改抛 StaleDataError,
  这里翻译成 409 `blog.version_conflict`;
- 只有**公开可见状态发生变化**时才登记 outbox 事件,草稿编辑不触发前端重建。
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from common.errors import ConflictError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from blog_service.core.reading import estimate_reading_minutes
from blog_service.models.blog import (
    ARCHIVED,
    DRAFT,
    PUBLISHED,
    VISIBILITY_PUBLIC,
    Post,
    PostRevision,
    Series,
    Tag,
    Topic,
)
from blog_service.repositories import PostRepository, RevisionRepository
from blog_service.schemas import PostCreate, PostUpdate, clean_demo
from blog_service.services.revisions import (
    record_post_event,
    record_revision,
    snapshot,
)
from blog_service.services.topics import (
    apply_topic_fields,
    find_topic,
    resolve_topic,
    validate_topic_fields,
)


def _now() -> datetime:
    return datetime.now(UTC)


def _version_conflict(post: Post, expected: int) -> ConflictError:
    return ConflictError(
        "blog.version_conflict",
        f"文章已被修改:当前版本 {post.version},请求版本 {expected}",
        details={"expected_version": expected, "current_version": post.version},
    )


def _ensure_version(post: Post, expected: int) -> None:
    if post.version != expected:
        raise _version_conflict(post, expected)


async def _ensure_series(session: AsyncSession, name: str) -> Series:
    series = await session.scalar(select(Series).where(Series.name == name))
    if series is None:
        series = Series(name=name)
        session.add(series)
        await session.flush()
    return series


async def _resolve_series(session: AsyncSession, name: str | None) -> Series | None:
    return None if name is None else await _ensure_series(session, name)


async def _ensure_tags(session: AsyncSession, names: list[str]) -> list[Tag]:
    unique: list[str] = []
    for raw in names:
        name = raw.strip()
        if name and name not in unique:
            unique.append(name)
    tags: list[Tag] = []
    for name in unique:
        tag = await session.scalar(select(Tag).where(Tag.name == name))
        if tag is None:
            tag = Tag(name=name)
            session.add(tag)
            await session.flush()
        tags.append(tag)
    return tags


def _publish_issues(post: Post) -> list[str]:
    issues: list[str] = []
    if not post.title.strip():
        issues.append("title 不能为空")
    if not post.description.strip():
        issues.append("description 不能为空")
    if not post.body_mdx.strip():
        issues.append("content 不能为空")
    if not post.tags:
        issues.append("至少需要一个标签")
    if post.series is not None and post.series_order is None:
        issues.append("属于系列时必须提供 seriesOrder")
    if post.topic is not None and post.topic_order is None:
        issues.append("属于专题时必须提供 topicOrder")
    return issues


def _ensure_publishable(post: Post) -> None:
    issues = _publish_issues(post)
    if issues:
        raise ConflictError(
            "blog.post_not_publishable",
            "文章还不能发布:" + "; ".join(issues),
            details={"issues": issues},
        )


def _apply_create_fields(
    post: Post,
    data: PostCreate,
    *,
    session_tags: list[Tag],
    series: Series | None,
    topic: Topic | None,
) -> None:
    post.title = data.title
    post.description = data.description
    post.published_on = date.fromisoformat(data.date)
    post.updated_on = date.fromisoformat(data.updated) if data.updated else None
    post.lang = data.lang
    post.visibility = data.visibility
    post.demo = (
        clean_demo(data.demo.model_dump(exclude_none=True)) if data.demo else None
    )
    post.body_mdx = data.content
    post.reading_minutes = estimate_reading_minutes(data.content)
    post.tags = session_tags
    post.series = series
    post.series_order = data.series_order
    apply_topic_fields(post, topic, data.topic_order, data.topic_part, data.source_url)


async def create_post(
    session: AsyncSession,
    *,
    account_id: str,
    api_key_id: str | None,
    data: PostCreate,
    record_events: bool = True,
) -> Post:
    """创建文章;slug 全局唯一(含已软删的,避免断链/复用)。"""
    repository = PostRepository(session)
    if await repository.get_by_slug(data.slug, include_deleted=True) is not None:
        raise ConflictError(
            "blog.slug_conflict",
            f"slug 已存在:{data.slug}",
            details={"slug": data.slug},
        )
    tags = await _ensure_tags(session, data.tags)
    series = await _resolve_series(session, data.series)
    topic = await resolve_topic(session, data.topic)
    post = Post(
        slug=data.slug,
        account_id=account_id,
        status=DRAFT,
        version=1,
        reading_minutes=1,
        body_mdx="",
    )
    _apply_create_fields(post, data, session_tags=tags, series=series, topic=topic)
    session.add(post)
    try:
        await session.flush()
    except IntegrityError as exc:  # 并发创建同 slug
        raise ConflictError(
            "blog.slug_conflict",
            f"slug 已存在:{data.slug}",
            details={"slug": data.slug},
        ) from exc

    if data.status == PUBLISHED:
        post.status = PUBLISHED
        _ensure_publishable(post)
        post.published_at = _now()
        await _flush_or_conflict(session, post)

    await record_revision(
        session, post, account_id=account_id, api_key_id=api_key_id, note="create"
    )
    if data.status == PUBLISHED and record_events:
        await record_post_event(session, post, "published", account_id=account_id)
    return post


async def _flush_or_conflict(session: AsyncSession, post: Post) -> None:
    try:
        await session.flush()
    except StaleDataError as exc:
        raise ConflictError(
            "blog.version_conflict",
            "文章已被其它写入修改,请刷新后重试",
            details={"slug": post.slug},
        ) from exc


async def _apply_update(session: AsyncSession, post: Post, data: PostUpdate) -> bool:
    """应用局部更新;返回是否真的有字段变化。"""
    fields = data.model_dump(exclude_unset=True)
    fields.pop("expected_version", None)
    if not fields:
        return False
    # 先解析标签/系列(建新行时会 flush),再改本行字段:否则中途 flush
    # 会把 post 也写一次,version_id_col 白白多加 1。
    has_tags = "tags" in fields
    new_tags = await _ensure_tags(session, fields["tags"]) if has_tags else []
    has_series = "series" in fields
    new_series = (
        await _resolve_series(session, fields["series"]) if has_series else None
    )
    has_topic = "topic" in fields
    new_topic = await resolve_topic(session, fields["topic"]) if has_topic else None
    if "title" in fields:
        post.title = fields["title"]
    if "description" in fields:
        post.description = fields["description"]
    if "date" in fields:
        post.published_on = date.fromisoformat(fields["date"])
    if "updated" in fields:
        post.updated_on = (
            date.fromisoformat(fields["updated"]) if fields["updated"] else None
        )
    if "lang" in fields:
        post.lang = fields["lang"]
    if fields.get("visibility") is not None:
        post.visibility = fields["visibility"]
    if "demo" in fields:
        post.demo = clean_demo(fields["demo"])
    if "content" in fields:
        post.body_mdx = fields["content"]
        post.reading_minutes = estimate_reading_minutes(fields["content"])
    if has_tags:
        post.tags = new_tags
    if has_series:
        post.series = new_series
        if new_series is None and "series_order" not in fields:
            post.series_order = None
    if "series_order" in fields:
        post.series_order = fields["series_order"]
    if has_topic:
        post.topic = new_topic
        if new_topic is None:
            if "topic_order" not in fields:
                post.topic_order = None
            if "topic_part" not in fields:
                post.topic_part = None
    if "topic_order" in fields:
        post.topic_order = fields["topic_order"]
    if "topic_part" in fields:
        post.topic_part = fields["topic_part"]
    if "source_url" in fields:
        post.source_url = fields["source_url"]
    if any(name in fields for name in ("topic", "topic_order", "topic_part")):
        validate_topic_fields(post)
    if post.status == PUBLISHED:
        _ensure_publishable(post)
    return True


async def update_post(
    session: AsyncSession,
    slug: str,
    data: PostUpdate,
    *,
    account_id: str,
    api_key_id: str | None,
    record_events: bool = True,
) -> Post:
    post = await PostRepository(session).require_by_slug(slug)
    _ensure_version(post, data.expected_version)
    before = snapshot(post)
    if not await _apply_update(session, post, data):
        return post
    if snapshot(post) == before:
        # 内容与元数据都没变化:不升版、不落修订(CLI 重复导入依赖这个幂等性)。
        return post
    await _flush_or_conflict(session, post)
    await record_revision(
        session, post, account_id=account_id, api_key_id=api_key_id, note="update"
    )
    if post.status == PUBLISHED and record_events:
        await record_post_event(session, post, "updated", account_id=account_id)
    return post


async def publish_post(
    session: AsyncSession,
    slug: str,
    *,
    expected_version: int,
    account_id: str,
    api_key_id: str | None,
    record_events: bool = True,
) -> Post:
    post = await PostRepository(session).require_by_slug(slug)
    _ensure_version(post, expected_version)
    if post.status == PUBLISHED:
        return post
    _ensure_publishable(post)
    post.status = PUBLISHED
    post.published_at = post.published_at or _now()
    post.archived_at = None
    await _flush_or_conflict(session, post)
    await record_revision(
        session, post, account_id=account_id, api_key_id=api_key_id, note="publish"
    )
    if record_events:
        await record_post_event(session, post, "published", account_id=account_id)
    return post


async def unpublish_post(
    session: AsyncSession,
    slug: str,
    *,
    expected_version: int,
    account_id: str,
    api_key_id: str | None,
    record_events: bool = True,
) -> Post:
    post = await PostRepository(session).require_by_slug(slug)
    _ensure_version(post, expected_version)
    if post.status == DRAFT:
        return post
    post.status = DRAFT
    post.published_at = None
    post.archived_at = None
    await _flush_or_conflict(session, post)
    await record_revision(
        session, post, account_id=account_id, api_key_id=api_key_id, note="unpublish"
    )
    if record_events:
        await record_post_event(session, post, "unpublished", account_id=account_id)
    return post


async def archive_post(
    session: AsyncSession,
    slug: str,
    *,
    expected_version: int,
    account_id: str,
    api_key_id: str | None,
    record_events: bool = True,
) -> Post:
    post = await PostRepository(session).require_by_slug(slug)
    _ensure_version(post, expected_version)
    if post.status == ARCHIVED:
        return post
    post.status = ARCHIVED
    post.archived_at = _now()
    await _flush_or_conflict(session, post)
    await record_revision(
        session, post, account_id=account_id, api_key_id=api_key_id, note="archive"
    )
    if record_events:
        await record_post_event(session, post, "archived", account_id=account_id)
    return post


async def delete_post(
    session: AsyncSession,
    slug: str,
    *,
    expected_version: int,
    account_id: str,
    api_key_id: str | None,
    record_events: bool = True,
) -> Post:
    post = await PostRepository(session).require_by_slug(slug)
    _ensure_version(post, expected_version)
    post.deleted_at = _now()
    await _flush_or_conflict(session, post)
    await record_revision(
        session, post, account_id=account_id, api_key_id=api_key_id, note="delete"
    )
    if record_events:
        await record_post_event(session, post, "deleted", account_id=account_id)
    return post


async def restore_post(
    session: AsyncSession,
    slug: str,
    *,
    expected_version: int,
    account_id: str,
    api_key_id: str | None,
    record_events: bool = True,
) -> Post:
    post = await PostRepository(session).require_by_slug(slug, include_deleted=True)
    _ensure_version(post, expected_version)
    if post.deleted_at is None:
        raise ConflictError(
            "blog.post_not_deleted", "文章未被删除,无需恢复", details={"slug": slug}
        )
    post.deleted_at = None
    if post.status == PUBLISHED:
        _ensure_publishable(post)
    await _flush_or_conflict(session, post)
    await record_revision(
        session, post, account_id=account_id, api_key_id=api_key_id, note="restore"
    )
    if record_events:
        await record_post_event(session, post, "restored", account_id=account_id)
    return post


async def list_revisions(session: AsyncSession, slug: str) -> list[PostRevision]:
    post = await PostRepository(session).require_by_slug(slug, include_deleted=True)
    return await RevisionRepository(session).list_for_post(post.id)


async def rollback_post(
    session: AsyncSession,
    slug: str,
    *,
    revision_id: str,
    expected_version: int,
    account_id: str,
    api_key_id: str | None,
    record_events: bool = True,
) -> Post:
    """回滚正文/frontmatter 到指定修订;保留当前发布状态,避免误发布。"""
    post = await PostRepository(session).require_by_slug(slug)
    _ensure_version(post, expected_version)
    revision = await RevisionRepository(session).require(revision_id)
    if revision.post_id != post.id:
        raise ConflictError(
            "blog.revision_mismatch",
            "该修订不属于这篇文章",
            details={"revision_id": revision_id, "slug": slug},
        )
    payload = revision.snapshot
    # 同样先解析关联表,避免中途 flush 触发两次 UPDATE。
    tags = await _ensure_tags(session, payload.get("tags", []))
    series = await _resolve_series(session, payload.get("series"))
    topic = await find_topic(session, payload.get("topic"))
    post.title = payload["title"]
    post.description = payload["description"]
    post.published_on = date.fromisoformat(payload["date"])
    post.updated_on = (
        date.fromisoformat(payload["updated"]) if payload.get("updated") else None
    )
    post.lang = payload.get("lang", "mixed")
    post.visibility = payload.get("visibility", VISIBILITY_PUBLIC)
    post.demo = payload.get("demo")
    post.body_mdx = payload["content"]
    post.reading_minutes = estimate_reading_minutes(post.body_mdx)
    post.tags = tags
    post.series = series
    post.series_order = payload.get("series_order")
    apply_topic_fields(
        post,
        topic,
        payload.get("topic_order"),
        payload.get("topic_part"),
        payload.get("source_url"),
    )
    if post.status == PUBLISHED:
        _ensure_publishable(post)
    await _flush_or_conflict(session, post)
    await record_revision(
        session,
        post,
        account_id=account_id,
        api_key_id=api_key_id,
        note=f"rollback to v{revision.version}",
    )
    if post.status == PUBLISHED and record_events:
        await record_post_event(session, post, "updated", account_id=account_id)
    return post
