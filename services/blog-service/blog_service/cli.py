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

from blog_service.api.v1.schemas import PostCreate, PostUpdate
from blog_service.core.config import Settings
from blog_service.importer.mdx import ParsedPost, dump_mdx, load_posts
from blog_service.repositories import PostRepository
from blog_service.services import editorial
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
    return asyncio.run(_run_export(args))


if __name__ == "__main__":
    raise SystemExit(main())
