"""专题写操作:创建/更新(版本乐观锁)与 outbox 事件。

专题不做修订历史:章节正文的修订在 blog_post_revisions,专题元信息只记
version 与 updated_at。归档(status=archived)是唯一的"删除"方式,章节保留。
"""

from __future__ import annotations

from typing import Any

from common.errors import ConflictError
from events.envelope import EventEnvelope
from events.outbox import OutboxRepository
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from blog_service.models.blog import TOPIC_ONGOING, Topic
from blog_service.repositories import TopicRepository
from blog_service.schemas_topics import (
    TopicCreate,
    TopicUpdate,
    clean_topic_source,
)


async def _record_event(
    session: AsyncSession, topic: Topic, *, account_id: str
) -> None:
    envelope = EventEnvelope.create(
        "blog.topic.updated.v1", {"slug": topic.slug}, account_id=account_id
    )
    await OutboxRepository(session).record(account_id, envelope)


def _apply_create(topic: Topic, data: TopicCreate) -> None:
    topic.title = data.title
    topic.subtitle = data.subtitle
    topic.description = data.description
    topic.intro_mdx = data.intro or ""
    topic.cover_key = data.cover_key
    topic.status = data.status
    topic.visibility = data.visibility
    topic.kind = data.kind
    topic.lang = data.lang
    topic.source = clean_topic_source(data.source)
    topic.sort_order = data.sort_order


def _state(topic: Topic) -> tuple[Any, ...]:
    return (
        topic.title,
        topic.subtitle,
        topic.description,
        topic.intro_mdx,
        topic.cover_key,
        topic.status,
        topic.visibility,
        topic.kind,
        topic.lang,
        topic.source,
        topic.sort_order,
    )


async def create_topic(
    session: AsyncSession,
    *,
    account_id: str,
    data: TopicCreate,
    record_events: bool = True,
) -> Topic:
    repository = TopicRepository(session)
    if await repository.get_by_slug(data.slug) is not None:
        raise ConflictError(
            "blog.topic_slug_conflict",
            f"专题 slug 已存在:{data.slug}",
            details={"slug": data.slug},
        )
    topic = Topic(
        slug=data.slug,
        account_id=account_id,
        status=TOPIC_ONGOING,
        version=1,
        intro_mdx="",
    )
    _apply_create(topic, data)
    session.add(topic)
    try:
        await session.flush()
    except IntegrityError as exc:  # 并发创建同 slug
        raise ConflictError(
            "blog.topic_slug_conflict",
            f"专题 slug 已存在:{data.slug}",
            details={"slug": data.slug},
        ) from exc
    if record_events:
        await _record_event(session, topic, account_id=account_id)
    return topic


def _apply_update(topic: Topic, data: TopicUpdate) -> bool:
    """应用显式传入的字段;返回是否有字段被写入(未比较值)。"""
    fields = data.model_dump(exclude_unset=True)
    fields.pop("expected_version", None)
    if "title" in fields and data.title is not None:
        topic.title = data.title
    if "subtitle" in fields:
        topic.subtitle = data.subtitle
    if "description" in fields and data.description is not None:
        topic.description = data.description
    if "intro" in fields:
        topic.intro_mdx = data.intro or ""
    if "cover_key" in fields:
        topic.cover_key = data.cover_key
    if "status" in fields and data.status is not None:
        topic.status = data.status
    if "visibility" in fields and data.visibility is not None:
        topic.visibility = data.visibility
    if "kind" in fields and data.kind is not None:
        topic.kind = data.kind
    if "lang" in fields and data.lang is not None:
        topic.lang = data.lang
    if "source" in fields:
        topic.source = clean_topic_source(data.source)
    if "sort_order" in fields and data.sort_order is not None:
        topic.sort_order = data.sort_order
    return bool(fields)


async def update_topic(
    session: AsyncSession,
    slug: str,
    data: TopicUpdate,
    *,
    account_id: str,
    record_events: bool = True,
) -> Topic:
    topic = await TopicRepository(session).require_by_slug(slug)
    if topic.version != data.expected_version:
        raise ConflictError(
            "blog.version_conflict",
            f"专题已被修改:当前版本 {topic.version},请求版本 {data.expected_version}",
            details={
                "expected_version": data.expected_version,
                "current_version": topic.version,
            },
        )
    before = _state(topic)
    if not _apply_update(topic, data):
        return topic
    if _state(topic) == before:
        return topic
    try:
        await session.flush()
    except StaleDataError as exc:
        raise ConflictError(
            "blog.version_conflict",
            "专题已被其它写入修改,请刷新后重试",
            details={"slug": slug},
        ) from exc
    if record_events:
        await _record_event(session, topic, account_id=account_id)
    return topic
