"""博客 ORM:文章、标签、系列、修订快照(账号字段记录作者/操作者)。

设计要点:

- slug 是**对外唯一标识**,创建后不可修改(改 slug 会断链、断 RSS guid);
- version 走 SQLAlchemy 的 version_id_col:同一篇文章并发写时后提交的一方
  抛 StaleDataError,由业务层翻译成 409,而不是静默覆盖;
- 删除是软删(deleted_at),保留 revisions 供回滚;公开查询永远过滤 deleted;
- 每次写操作落一条 revisions 快照(snapshot 存发布所需的全部字段)。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from database.base import AccountMixin, Base, TimestampMixin, UUIDMixin
from sqlalchemy import (
    JSON,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

# 文章与标签的多对多关联表(不单独建模型:没有业务字段)
post_tags = Table(
    "blog_post_tags",
    Base.metadata,
    Column(
        "post_id",
        String(32),
        ForeignKey("blog_posts.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "tag_id",
        String(32),
        ForeignKey("blog_tags.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)

DRAFT = "draft"
PUBLISHED = "published"
ARCHIVED = "archived"
POST_STATUSES = (DRAFT, PUBLISHED, ARCHIVED)

# 专题(书)的生命周期:连载中 / 已完成 / 已归档(公开面不可见)
TOPIC_ONGOING = "ongoing"
TOPIC_COMPLETED = "completed"
TOPIC_ARCHIVED = "archived"
TOPIC_STATUSES = (TOPIC_ONGOING, TOPIC_COMPLETED, TOPIC_ARCHIVED)

# 专题内容性质:原创 / 翻译 / 转载整理
TOPIC_ORIGINAL = "original"
TOPIC_TRANSLATION = "translation"
TOPIC_REPRINT = "reprint"
TOPIC_KINDS = (TOPIC_ORIGINAL, TOPIC_TRANSLATION, TOPIC_REPRINT)

# 内容可见性:public 对访客开放,private 仅登录用户可见。
VISIBILITY_PUBLIC = "public"
VISIBILITY_PRIVATE = "private"
VISIBILITIES = (VISIBILITY_PUBLIC, VISIBILITY_PRIVATE)


class Tag(UUIDMixin, TimestampMixin, Base):
    """标签:name 全局唯一(不区分大小写由写入侧归一化)。"""

    __tablename__ = "blog_tags"

    name: Mapped[str] = mapped_column(String(24), unique=True, index=True)
    posts: Mapped[list[Post]] = relationship(secondary=post_tags, back_populates="tags")


class Series(UUIDMixin, TimestampMixin, Base):
    """系列:文章按 series_order 排序阅读。"""

    __tablename__ = "blog_series"

    name: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    posts: Mapped[list[Post]] = relationship(back_populates="series")


class Topic(UUIDMixin, AccountMixin, TimestampMixin, Base):
    """专题(一本"书"):导向页 + 分篇分章,承载深度技术记录与转载/翻译。

    - slug 对外唯一且建后不可改;status=archived 时公开面不可见;
    - source 记录转载/翻译的来源与许可(专题级),章节级另有 source_url;
    - version 与文章一样走 version_id_col,并发写撞版本抛 StaleDataError。
    """

    __tablename__ = "blog_topics"

    slug: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(80))
    subtitle: Mapped[str | None] = mapped_column(String(160), nullable=True)
    description: Mapped[str] = mapped_column(String(200))
    intro_mdx: Mapped[str] = mapped_column(Text, default="")
    # 封面复用 blog_media 的 key(media/<uuid32>.<ext>),为空则不展示封面
    cover_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default=TOPIC_ONGOING, index=True)
    visibility: Mapped[str] = mapped_column(
        String(16), default=VISIBILITY_PUBLIC, index=True
    )
    kind: Mapped[str] = mapped_column(String(16), default=TOPIC_ORIGINAL)
    lang: Mapped[str] = mapped_column(String(16), default="mixed")
    source: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    posts: Mapped[list[Post]] = relationship(back_populates="topic")

    __mapper_args__ = {"version_id_col": version}


class Post(UUIDMixin, AccountMixin, TimestampMixin, Base):
    """一篇文章:frontmatter 字段 + MDX 正文。"""

    __tablename__ = "blog_posts"

    slug: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(String(200))
    # frontmatter 的 date/updated(文章日期,不是入库时间)
    published_on: Mapped[date] = mapped_column(Date)
    updated_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default=DRAFT, index=True)
    visibility: Mapped[str] = mapped_column(
        String(16), default=VISIBILITY_PUBLIC, index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    reading_minutes: Mapped[int] = mapped_column(Integer, default=1)
    body_mdx: Mapped[str] = mapped_column(Text, default="")
    lang: Mapped[str] = mapped_column(String(16), default="mixed")
    demo: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    archived_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    series_id: Mapped[str | None] = mapped_column(
        ForeignKey("blog_series.id", ondelete="SET NULL"), index=True, nullable=True
    )
    series_order: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 专题章节:topic_order 必填(由 schema/服务层保证),topic_part 是"部/篇"
    topic_id: Mapped[str | None] = mapped_column(
        ForeignKey("blog_topics.id", ondelete="SET NULL"), index=True, nullable=True
    )
    topic_order: Mapped[int | None] = mapped_column(Integer, nullable=True)
    topic_part: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # 转载/翻译章节的原文链接(专题级来源在 blog_topics.source)
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    tags: Mapped[list[Tag]] = relationship(
        secondary=post_tags,
        back_populates="posts",
        lazy="selectin",
        order_by="Tag.name",
    )
    series: Mapped[Series | None] = relationship(back_populates="posts", lazy="joined")
    topic: Mapped[Topic | None] = relationship(back_populates="posts", lazy="joined")

    # 乐观锁:UPDATE ... WHERE version = 旧值,并发冲突抛 StaleDataError
    __mapper_args__ = {"version_id_col": version}


class Media(UUIDMixin, AccountMixin, TimestampMixin, Base):
    """上传的图片元数据;二进制本身落对象存储(artifact store)。

    key 是对外唯一标识(形如 media/<uuid32>.png),写入后不可改;
    删除走软删,但公开读取会立即 404(缓存由浏览器 ETag 控制)。
    """

    __tablename__ = "blog_media"

    key: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    visibility: Mapped[str] = mapped_column(
        String(16), default=VISIBILITY_PUBLIC, index=True
    )
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(120))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class PostRevision(UUIDMixin, TimestampMixin, Base):
    """文章修订快照:每次写操作一份,支持回滚与审计。"""

    __tablename__ = "blog_post_revisions"
    __table_args__ = (
        UniqueConstraint(
            "post_id", "version", name="uq_blog_post_revisions_post_id_version"
        ),
    )

    post_id: Mapped[str] = mapped_column(
        ForeignKey("blog_posts.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    actor_account_id: Mapped[str | None] = mapped_column(
        String(32), index=True, nullable=True
    )
    api_key_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)
