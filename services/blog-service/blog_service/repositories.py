"""博客仓储:文章/标签/系列/修订。

博客是单站点、公开读的服务:公开查询匿名,不需要账号过滤,所以统一用
无账号语义的 Repository;account_id 只作为作者/操作者记录在行上。
"""

from __future__ import annotations

from database.repository import Repository
from sqlalchemy import select

from blog_service.models.blog import Post, PostRevision, Series, Tag, Topic


class PostRepository(Repository[Post]):
    model = Post
    not_found_code = "blog.post_not_found"
    not_found_message = "文章不存在"
    id_detail_key = "slug"

    async def get_by_slug(
        self, slug: str, *, include_deleted: bool = False
    ) -> Post | None:
        criteria = [Post.slug == slug]
        if not include_deleted:
            criteria.append(Post.deleted_at.is_(None))
        return await self.session.scalar(select(Post).where(*criteria))

    async def require_by_slug(
        self, slug: str, *, include_deleted: bool = False
    ) -> Post:
        post = await self.get_by_slug(slug, include_deleted=include_deleted)
        if post is None:
            raise self._not_found(slug)
        return post


class TagRepository(Repository[Tag]):
    model = Tag
    not_found_code = "blog.tag_not_found"
    not_found_message = "标签不存在"
    id_detail_key = "tag"

    async def get_by_name(self, name: str) -> Tag | None:
        return await self.session.scalar(select(Tag).where(Tag.name == name))


class SeriesRepository(Repository[Series]):
    model = Series
    not_found_code = "blog.series_not_found"
    not_found_message = "系列不存在"
    id_detail_key = "series"

    async def get_by_name(self, name: str) -> Series | None:
        return await self.session.scalar(select(Series).where(Series.name == name))


class TopicRepository(Repository[Topic]):
    model = Topic
    not_found_code = "blog.topic_not_found"
    not_found_message = "专题不存在"
    id_detail_key = "slug"

    async def get_by_slug(self, slug: str) -> Topic | None:
        return await self.session.scalar(select(Topic).where(Topic.slug == slug))

    async def require_by_slug(self, slug: str) -> Topic:
        topic = await self.get_by_slug(slug)
        if topic is None:
            raise self._not_found(slug)
        return topic


class RevisionRepository(Repository[PostRevision]):
    model = PostRevision
    not_found_code = "blog.revision_not_found"
    not_found_message = "修订不存在"
    id_detail_key = "revision_id"

    async def list_for_post(self, post_id: str) -> list[PostRevision]:
        rows = await self.session.scalars(
            select(PostRevision)
            .where(PostRevision.post_id == post_id)
            .order_by(PostRevision.version.desc())
        )
        return list(rows)
