from __future__ import annotations

import pytest
from blog_service.api.v1.schemas import PostCreate, PostUpdate
from blog_service.services import editorial, posts
from common.errors import ConflictError, NotFoundError
from events.outbox import OutboxEvent
from pydantic import ValidationError
from sqlalchemy import select


async def _create(session, slug: str, **overrides):
    payload = {
        "slug": slug,
        "title": f"标题 {slug}",
        "description": "描述",
        "date": "2026-01-02",
        "tags": ["typescript"],
        "content": "# 正文\n\n内容。",
        "status": "draft",
    }
    payload.update(overrides)
    return await editorial.create_post(
        session,
        account_id="acc",
        api_key_id="key",
        data=PostCreate(**payload),
        record_events=False,
    )


async def _transition(session, slug, action: str, version: int):
    return await getattr(editorial, f"{action}_post")(
        session,
        slug,
        expected_version=version,
        account_id="acc",
        api_key_id=None,
        record_events=False,
    )


async def test_create_conflicts_and_publishable_checks(db_session):
    await _create(db_session, "one")
    with pytest.raises(ConflictError) as exc:
        await _create(db_session, "one")
    assert exc.value.code == "blog.slug_conflict"

    with pytest.raises(ConflictError) as exc:
        await _create(
            db_session,
            "series-post",
            series="agent",
            series_order=1,
            status="published",
            content=" ",
        )
    assert exc.value.code == "blog.post_not_publishable"
    assert "content 不能为空" in exc.value.details["issues"]

    # 系列与 seriesOrder 的成对约束由 schema 提前拦住,不会进到服务层
    with pytest.raises(ValidationError):
        PostCreate(
            slug="no-order",
            title="标题",
            description="描述",
            date="2026-01-02",
            tags=["ts"],
            content="# 正文",
            series="agent",
        )
    with pytest.raises(ValidationError):
        PostCreate(
            slug="no-tags",
            title="标题",
            description="描述",
            date="2026-01-02",
            tags=[],
            content="# 正文",
        )


async def test_create_published_records_outbox_event(db_session):
    post = await editorial.create_post(
        db_session,
        account_id="acc",
        api_key_id=None,
        data=PostCreate(
            slug="published",
            title="标题",
            description="描述",
            date="2026-01-02",
            tags=["ts"],
            content="# 正文",
            status="published",
        ),
        record_events=True,
    )
    assert post.status == "published"
    event = await db_session.scalar(select(OutboxEvent))
    assert event is not None
    assert event.event_type == "blog.post.published.v1"
    assert event.payload["slug"] == "published"


async def test_update_all_fields_and_noop(db_session):
    post = await _create(db_session, "edit")
    version = post.version
    updated = await editorial.update_post(
        db_session,
        "edit",
        PostUpdate(
            expected_version=version,
            title="新标题",
            description="新描述",
            date="2026-03-04",
            updated="2026-03-05",
            lang="python",
            demo={"repo": "r", "status": "runnable"},
            content="# 新正文",
            tags=["python", "ts"],
            series="agent",
            series_order=2,
        ),
        account_id="acc",
        api_key_id=None,
        record_events=False,
    )
    assert updated.version == version + 1
    assert updated.series.name == "agent"
    assert updated.series_order == 2
    assert updated.updated_on.isoformat() == "2026-03-05"
    assert [tag.name for tag in updated.tags] == ["python", "ts"]

    same = await editorial.update_post(
        db_session,
        "edit",
        PostUpdate(expected_version=updated.version, title="新标题"),
        account_id="acc",
        api_key_id=None,
        record_events=False,
    )
    assert same.version == updated.version

    cleared = await editorial.update_post(
        db_session,
        "edit",
        PostUpdate(expected_version=same.version, series=None),
        account_id="acc",
        api_key_id=None,
        record_events=False,
    )
    assert cleared.series is None
    assert cleared.series_order is None

    with pytest.raises(ConflictError) as exc:
        await editorial.update_post(
            db_session,
            "edit",
            PostUpdate(expected_version=1, title="旧版本"),
            account_id="acc",
            api_key_id=None,
            record_events=False,
        )
    assert exc.value.code == "blog.version_conflict"


async def test_transitions_and_restore(db_session):
    post = await _create(db_session, "life")
    published = await _transition(db_session, "life", "publish", post.version)
    assert published.status == "published"
    assert published.published_at is not None

    again = await _transition(db_session, "life", "publish", published.version)
    assert again.version == published.version

    unpublished = await _transition(db_session, "life", "unpublish", again.version)
    assert unpublished.status == "draft"
    assert unpublished.published_at is None

    same = await _transition(db_session, "life", "unpublish", unpublished.version)
    assert same.version == unpublished.version

    archived = await _transition(db_session, "life", "archive", same.version)
    assert archived.status == "archived"
    same_archive = await _transition(db_session, "life", "archive", archived.version)
    assert same_archive.version == archived.version

    with pytest.raises(ConflictError) as exc:
        await _transition(db_session, "life", "restore", same_archive.version)
    assert exc.value.code == "blog.post_not_deleted"

    deleted = await _transition(db_session, "life", "delete", same_archive.version)
    assert deleted.deleted_at is not None
    restored = await _transition(db_session, "life", "restore", deleted.version)
    assert restored.deleted_at is None
    assert restored.status == "archived"


async def test_rollback_and_mismatch(db_session):
    post = await _create(db_session, "rb")
    first_revision = (await editorial.list_revisions(db_session, "rb"))[0]
    changed = await editorial.update_post(
        db_session,
        "rb",
        PostUpdate(expected_version=post.version, title="改坏"),
        account_id="acc",
        api_key_id=None,
        record_events=False,
    )
    changed_version = changed.version
    rolled = await editorial.rollback_post(
        db_session,
        "rb",
        revision_id=first_revision.id,
        expected_version=changed_version,
        account_id="acc",
        api_key_id=None,
        record_events=False,
    )
    assert rolled.title == post.title
    # rolled 与 changed 是同一个会话对象,必须先取整数再断言
    assert rolled.version == changed_version + 1

    other = await _create(db_session, "other")
    other_revision = (await editorial.list_revisions(db_session, "other"))[0]
    with pytest.raises(ConflictError) as exc:
        await editorial.rollback_post(
            db_session,
            "rb",
            revision_id=other_revision.id,
            expected_version=rolled.version,
            account_id="acc",
            api_key_id=None,
            record_events=False,
        )
    assert exc.value.code == "blog.revision_mismatch"
    assert other is not None


async def test_queries_and_admin_list(db_session):
    await _create(
        db_session,
        "old",
        status="published",
        date="2025-01-01",
        tags=["ts"],
        title="TypeScript 类型体操",
    )
    await _create(
        db_session,
        "new",
        status="published",
        date="2026-01-01",
        tags=["python"],
        lang="python",
        series="agent",
        series_order=1,
        title="Python 笔记",
    )
    await _create(db_session, "draft", title="草稿")

    assert [p.slug for p in await posts.list_published(db_session)] == [
        "new",
        "old",
    ]
    assert [p.slug for p in await posts.list_published(db_session, tag="python")] == [
        "new"
    ]
    assert [p.slug for p in await posts.list_published(db_session, series="agent")] == [
        "new"
    ]
    assert [p.slug for p in await posts.list_published(db_session, year=2025)] == [
        "old"
    ]
    assert [p.slug for p in await posts.list_published(db_session, lang="python")] == [
        "new"
    ]
    assert [
        p.slug for p in await posts.list_published(db_session, query="类型体操")
    ] == ["old"]

    assert await posts.require_published(db_session, "new") is not None
    with pytest.raises(NotFoundError):
        await posts.require_published(db_session, "draft")
    with pytest.raises(NotFoundError):
        await posts.get_admin(db_session, "missing")
    assert (await posts.get_admin(db_session, "draft")).slug == "draft"

    newer, older = await posts.adjacent(db_session, "new")
    assert newer is None
    assert older.slug == "old"
    newer, older = await posts.adjacent(db_session, "old")
    assert newer.slug == "new"
    assert older is None

    counts = dict(await posts.list_tags(db_session))
    assert counts == {"python": 1, "ts": 1}
    assert [p.slug for p in await posts.posts_by_tag(db_session, "ts")] == ["old"]
    assert [p.slug for p in await posts.posts_by_tag(db_session, "python")] == ["new"]

    series = await posts.list_series(db_session)
    assert series[0][0] == "agent"
    assert series[0][2] == "2026-01-01"
    assert [p.slug for p in await posts.posts_by_series(db_session, "agent")] == ["new"]
    assert await posts.posts_by_series(db_session, "missing") == []

    archive = await posts.list_archive(db_session)
    assert [year for year, _ in archive] == ["2026", "2025"]

    admin = await posts.list_admin(db_session, status="draft")
    assert [p.slug for p in admin] == ["draft"]
    admin_all = await posts.list_admin(db_session, include_deleted=True)
    assert len(admin_all) == 3
