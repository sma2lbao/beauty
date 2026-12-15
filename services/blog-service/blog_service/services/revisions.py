"""修订快照与 outbox 事件:文章写操作的共用落账逻辑。

从 editorial 拆出,保证单文件不超过 Python 体量 ratchet(500 行);
editorial 只负责「改字段、判版本、决定事件」。
"""

from __future__ import annotations

from typing import Any

from events.envelope import EventEnvelope
from events.outbox import OutboxRepository
from sqlalchemy.ext.asyncio import AsyncSession

from blog_service.models.blog import Post, PostRevision


def snapshot(post: Post) -> dict[str, Any]:
    """发布与回滚所需的全部字段;软删/状态也在内,便于审计。"""
    return {
        "slug": post.slug,
        "title": post.title,
        "description": post.description,
        "date": post.published_on.isoformat(),
        "updated": post.updated_on.isoformat() if post.updated_on else None,
        "tags": [tag.name for tag in post.tags],
        "series": post.series.name if post.series else None,
        "series_order": post.series_order,
        "topic": post.topic.slug if post.topic else None,
        "topic_order": post.topic_order,
        "topic_part": post.topic_part,
        "source_url": post.source_url,
        "lang": post.lang,
        "visibility": post.visibility,
        "demo": post.demo,
        "content": post.body_mdx,
        "status": post.status,
        "deleted": post.deleted_at is not None,
    }


async def record_revision(
    session: AsyncSession,
    post: Post,
    *,
    account_id: str | None,
    api_key_id: str | None,
    note: str | None = None,
) -> PostRevision:
    revision = PostRevision(
        post_id=post.id,
        version=post.version,
        snapshot=snapshot(post),
        actor_account_id=account_id,
        api_key_id=api_key_id,
        note=note,
    )
    session.add(revision)
    await session.flush()
    return revision


async def record_post_event(
    session: AsyncSession, post: Post, action: str, *, account_id: str
) -> None:
    """公开可见状态变化才调用;payload 带 topic 供前端失效专题缓存。"""
    envelope = EventEnvelope.create(
        f"blog.post.{action}.v1",
        {
            "slug": post.slug,
            "status": post.status,
            "visibility": post.visibility,
            "tags": [tag.name for tag in post.tags],
            "series": post.series.name if post.series else None,
            "topic": post.topic.slug if post.topic else None,
        },
        account_id=account_id,
    )
    await OutboxRepository(session).record(account_id, envelope)
