"""blog-service 运维 CLI:

    uv run python -m blog_service.cli import --content-dir ../../apps/blog/content
    uv run python -m blog_service.cli export --output-dir /tmp/blog-export

导入是**幂等 upsert**:

- 默认按 slug 跳过已存在的文章(可反复执行);
- `--update` 表示已存在的文章用 MDX 内容覆盖(升版并落修订);
- 草稿(frontmatter `draft: true`)以 draft 状态入库,其余直接发布;
- 导入不写 outbox 事件(避免一次性触发几十次 ISR 失效)。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from database.session import create_session_factory, session_scope

from blog_service.core.config import Settings
from blog_service.importer.mdx import ParsedPost, dump_mdx, load_posts
from blog_service.importer.topic import ParsedChapter, ParsedTopic, load_topic
from blog_service.repositories import PostRepository, TopicRepository
from blog_service.schemas import PostCreate, PostUpdate
from blog_service.schemas_topics import TopicCreate, TopicUpdate
from blog_service.services import editorial, topic_editorial
from blog_service.services import posts as post_queries


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="blog", description="blog-service CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    importer = sub.add_parser("import", help="导入 MDX 到数据库")
    importer.add_argument("--content-dir", required=True, type=Path)
    importer.add_argument(
        "--account-id",
        default="import",
        help="写入文章的历史账号 id(默认 import,<=32 字符)",
    )
    importer.add_argument("--dry-run", action="store_true", help="只解析校验")
    importer.add_argument(
        "--update", action="store_true", help="已存在的 slug 用文件内容覆盖"
    )

    exporter = sub.add_parser("export", help="把数据库文章导出为 MDX")
    exporter.add_argument("--output-dir", required=True, type=Path)

    topic_importer = sub.add_parser(
        "import-topic", help="导入专题目录(topic.yml + 章节 markdown)"
    )
    topic_importer.add_argument("--dir", required=True, type=Path, dest="directory")
    topic_importer.add_argument(
        "--account-id",
        default="import",
        help="写入专题/章节的历史账号 id(默认 import,<=32 字符)",
    )
    topic_importer.add_argument("--dry-run", action="store_true", help="只解析校验")
    topic_importer.add_argument(
        "--update", action="store_true", help="已存在的专题/章节用目录内容覆盖"
    )
    topic_importer.add_argument(
        "--publish",
        action="store_true",
        help="发布章节(默认全部建为草稿;frontmatter draft:true 的章节仍保持草稿)",
    )
    return parser


async def _run_import(args: argparse.Namespace) -> int:
    if len(args.account_id) > 32:
        print("account-id 不能超过 32 字符", file=sys.stderr)
        return 2
    content_dir: Path = args.content_dir
    if not content_dir.is_dir():
        print(f"内容目录不存在:{content_dir}", file=sys.stderr)
        return 2
    parsed, errors = load_posts(content_dir)
    for error in errors:
        print(f"  ✗ {error}")
    print(f"解析完成:{len(parsed)} 篇通过,{len(errors)} 篇失败")
    if args.dry_run or errors:
        return 1 if errors else 0

    settings = Settings()
    factory = create_session_factory(settings.database_url)
    created = updated = skipped = 0
    try:
        async with session_scope(factory) as session:
            repository = PostRepository(session)
            for post in parsed:
                existing = await repository.get_by_slug(post.slug, include_deleted=True)
                if existing is None:
                    await _create(session, post, args.account_id)
                    created += 1
                elif args.update:
                    await _update(session, post, args.account_id)
                    updated += 1
                else:
                    skipped += 1
    finally:
        await factory.engine.dispose()
    print(f"导入完成:新建 {created},更新 {updated},跳过 {skipped}")
    return 0


async def _create(session: Any, post: ParsedPost, account_id: str) -> None:
    data = PostCreate(
        slug=post.slug,
        content=post.content,
        status="draft" if post.draft else "published",
        **post.frontmatter.model_dump(),
    )
    await editorial.create_post(
        session,
        account_id=account_id,
        api_key_id=None,
        data=data,
        record_events=False,
    )


async def _update(session: Any, post: ParsedPost, account_id: str) -> None:
    current = await PostRepository(session).require_by_slug(
        post.slug, include_deleted=True
    )
    data = PostUpdate(
        expected_version=current.version,
        content=post.content,
        **post.frontmatter.model_dump(),
    )
    result = await editorial.update_post(
        session,
        post.slug,
        data,
        account_id=account_id,
        api_key_id=None,
        record_events=False,
    )
    if post.draft and result.status == "published":
        await editorial.unpublish_post(
            session,
            post.slug,
            expected_version=result.version,
            account_id=account_id,
            api_key_id=None,
            record_events=False,
        )
    elif not post.draft and result.status == "draft":
        await editorial.publish_post(
            session,
            post.slug,
            expected_version=result.version,
            account_id=account_id,
            api_key_id=None,
            record_events=False,
        )


def _chapter_fields(chapter: ParsedChapter, topic_slug: str) -> dict[str, Any]:
    return {
        "title": chapter.title,
        "description": chapter.description,
        "date": chapter.date,
        "tags": chapter.tags,
        "topic": topic_slug,
        "topic_order": chapter.order,
        "topic_part": chapter.part,
        "source_url": chapter.source_url,
        "visibility": chapter.visibility,
    }


def _chapter_status(chapter: ParsedChapter, publish: bool) -> str:
    return "published" if publish and not chapter.draft else "draft"


async def _create_chapter(
    session: Any,
    chapter: ParsedChapter,
    manifest: TopicCreate,
    args: argparse.Namespace,
) -> None:
    data = PostCreate(
        slug=chapter.slug,
        content=chapter.content,
        status=_chapter_status(chapter, args.publish),
        lang=manifest.lang,
        **_chapter_fields(chapter, manifest.slug),
    )
    await editorial.create_post(
        session,
        account_id=args.account_id,
        api_key_id=None,
        data=data,
        record_events=False,
    )


async def _update_chapter(
    session: Any,
    chapter: ParsedChapter,
    manifest: TopicCreate,
    args: argparse.Namespace,
) -> None:
    current = await PostRepository(session).require_by_slug(
        chapter.slug, include_deleted=True
    )
    data = PostUpdate(
        expected_version=current.version,
        content=chapter.content,
        lang=manifest.lang,
        **_chapter_fields(chapter, manifest.slug),
    )
    result = await editorial.update_post(
        session,
        chapter.slug,
        data,
        account_id=args.account_id,
        api_key_id=None,
        record_events=False,
    )
    target = _chapter_status(chapter, args.publish)
    if target == "published" and result.status != "published":
        await editorial.publish_post(
            session,
            chapter.slug,
            expected_version=result.version,
            account_id=args.account_id,
            api_key_id=None,
            record_events=False,
        )
    elif target == "draft" and result.status != "draft":
        await editorial.unpublish_post(
            session,
            chapter.slug,
            expected_version=result.version,
            account_id=args.account_id,
            api_key_id=None,
            record_events=False,
        )


def _topic_update(parsed: ParsedTopic, version: int) -> TopicUpdate:
    manifest = parsed.manifest
    return TopicUpdate(
        expected_version=version,
        title=manifest.title,
        subtitle=manifest.subtitle,
        description=manifest.description,
        intro=parsed.intro,
        cover_key=manifest.cover_key,
        status=manifest.status,
        visibility=manifest.visibility,
        kind=manifest.kind,
        lang=manifest.lang,
        source=manifest.source,
        sort_order=manifest.sort_order,
    )


async def _run_import_topic(args: argparse.Namespace) -> int:
    if len(args.account_id) > 32:
        print("account-id 不能超过 32 字符", file=sys.stderr)
        return 2
    directory: Path = args.directory
    if not directory.is_dir():
        print(f"专题目录不存在:{directory}", file=sys.stderr)
        return 2
    parsed, errors = load_topic(directory)
    for error in errors:
        print(f"  ✗ {error}")
    if parsed is None:
        return 2
    print(f"解析完成:专题 1 个,章节 {len(parsed.chapters)} 篇,{len(errors)} 个错误")
    if args.dry_run or errors:
        return 1 if errors else 0

    settings = Settings()
    factory = create_session_factory(settings.database_url)
    created = updated = skipped = 0
    try:
        async with session_scope(factory) as session:
            repository = PostRepository(session)
            existing_topic = await TopicRepository(session).get_by_slug(
                parsed.manifest.slug
            )
            if existing_topic is None:
                topic = await topic_editorial.create_topic(
                    session,
                    account_id=args.account_id,
                    data=parsed.manifest.model_copy(update={"intro": parsed.intro}),
                    record_events=False,
                )
            elif args.update:
                topic = await topic_editorial.update_topic(
                    session,
                    parsed.manifest.slug,
                    _topic_update(parsed, existing_topic.version),
                    account_id=args.account_id,
                    record_events=False,
                )
            else:
                topic = existing_topic
            for chapter in parsed.chapters:
                existing = await repository.get_by_slug(
                    chapter.slug, include_deleted=True
                )
                if existing is None:
                    await _create_chapter(session, chapter, parsed.manifest, args)
                    created += 1
                elif args.update:
                    await _update_chapter(session, chapter, parsed.manifest, args)
                    updated += 1
                else:
                    skipped += 1
    finally:
        await factory.engine.dispose()
    print(f"导入完成:专题 {topic.slug},新建 {created},更新 {updated},跳过 {skipped}")
    return 0


async def _run_export(args: argparse.Namespace) -> int:
    output_dir: Path = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    settings = Settings()
    factory = create_session_factory(settings.database_url)
    rows: list[Any] = []
    try:
        async with session_scope(factory) as session:
            rows = await post_queries.list_admin(
                session, include_deleted=True, limit=1000
            )
            for row in rows:
                target = output_dir / f"{row.slug}.mdx"
                target.write_text(dump_mdx(row), encoding="utf-8")
    finally:
        await factory.engine.dispose()
    print(f"已导出 {len(rows)} 篇到 {output_dir}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "import":
        return asyncio.run(_run_import(args))
    if args.command == "import-topic":
        return asyncio.run(_run_import_topic(args))
    return asyncio.run(_run_export(args))


if __name__ == "__main__":
    raise SystemExit(main())
