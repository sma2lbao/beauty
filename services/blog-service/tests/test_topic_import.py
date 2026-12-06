from __future__ import annotations

import asyncio

from blog_service import cli
from blog_service.core.config import Settings
from blog_service.importer.topic import load_topic
from blog_service.models.blog import Post, Topic
from database.base import Base
from database.session import create_session_factory, session_scope
from sqlalchemy import select

TOPIC_YML = """\
slug: fastapi
title: FastAPI 精读
subtitle: 从入门到进阶
description: 逐章精读 FastAPI 官方文档。
kind: translation
lang: python
status: ongoing
date: 2026-12-01
tags: [fastapi, python]
sortOrder: 3
source:
  title: FastAPI Documentation
  url: https://fastapi.tiangolo.com/
  author: Sebastián Ramírez
  license: MIT
  licenseUrl: https://github.com/fastapi/fastapi/blob/master/LICENSE
intro: |
  ## 专题导读

  YAML 里的导读。
"""

CHAPTER_1 = """\
---
title: 路径参数
part: 教程 - 用户指南
sourceUrl: https://fastapi.tiangolo.com/tutorial/path-params/
---

路径参数用来从 URL 里取变量。
"""

CHAPTER_2 = """\
---
title: 查询参数
description: 手写的摘要
tags: [fastapi]
---

查询参数用来过滤结果。
"""

CHAPTER_PART_DIR = """\
---
title: 更大的应用
order: 9
---

用 APIRouter 拆分应用。
"""

INTRO_MDX = """\
## 自定义导读

intro.mdx 优先于 topic.yml。
"""


def _settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        database_url=f"sqlite+aiosqlite:///{tmp_path}/topic-cli.db",
        auto_create_tables=False,
        internal_secret="",
        outbox_enabled=False,
    )


def _prepare(url: str) -> None:
    async def run() -> None:
        factory = create_session_factory(url)
        async with factory.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        await factory.engine.dispose()

    asyncio.run(run())


def _topic_dir(tmp_path):
    directory = tmp_path / "fastapi"
    directory.mkdir()
    (directory / "topic.yml").write_text(TOPIC_YML, encoding="utf-8")
    (directory / "intro.mdx").write_text(INTRO_MDX, encoding="utf-8")
    (directory / "01-path-params.mdx").write_text(CHAPTER_1, encoding="utf-8")
    (directory / "02-query-params.mdx").write_text(CHAPTER_2, encoding="utf-8")
    advanced = directory / "advanced"
    advanced.mkdir()
    (advanced / "01-bigger-applications.mdx").write_text(
        CHAPTER_PART_DIR, encoding="utf-8"
    )
    return directory


async def _snapshot(url: str) -> tuple[Topic | None, list[Post]]:
    factory = create_session_factory(url)
    try:
        async with session_scope(factory) as session:
            topic = await session.scalar(select(Topic))
            posts = list(await session.scalars(select(Post).order_by(Post.slug)))
            return topic, posts
    finally:
        await factory.engine.dispose()


def test_load_topic_derives_fields(tmp_path):
    parsed, errors = load_topic(_topic_dir(tmp_path))
    assert errors == []
    assert parsed is not None
    assert parsed.manifest.slug == "fastapi"
    assert parsed.intro.startswith("## 自定义导读")
    assert [chapter.slug for chapter in parsed.chapters] == [
        "01-path-params",
        "02-query-params",
        "advanced-01-bigger-applications",
    ]
    first, second, nested = parsed.chapters
    assert first.order == 1
    assert first.part == "教程 - 用户指南"
    assert first.description == "路径参数用来从 URL 里取变量。"
    assert first.date == "2026-12-01"
    assert first.tags == ["fastapi", "python"]
    assert first.source_url.endswith("/tutorial/path-params/")
    assert second.description == "手写的摘要"
    assert nested.order == 9
    assert nested.part == "advanced"


def test_load_topic_reports_errors(tmp_path):
    directory = tmp_path / "broken"
    directory.mkdir()
    assert load_topic(directory)[0] is None
    assert "topic.yml" in str(load_topic(directory)[1][0])

    (directory / "topic.yml").write_text("slug: x\n", encoding="utf-8")
    parsed, errors = load_topic(directory)
    assert parsed is None
    assert errors

    (directory / "topic.yml").write_text(TOPIC_YML, encoding="utf-8")
    (directory / "bad.mdx").write_text("没有 frontmatter", encoding="utf-8")
    parsed, errors = load_topic(directory)
    assert parsed is not None
    assert len(errors) == 1
    assert "frontmatter" in str(errors[0])


def test_cli_import_topic_defaults_to_draft(tmp_path, monkeypatch, capsys):
    settings = _settings(tmp_path)
    _prepare(settings.database_url)
    monkeypatch.setattr(cli, "Settings", lambda: settings)
    directory = _topic_dir(tmp_path)

    assert cli.main(["import-topic", "--dir", str(directory)]) == 0
    output = capsys.readouterr().out
    assert "新建 3" in output

    topic, posts = asyncio.run(_snapshot(settings.database_url))
    assert topic is not None
    assert topic.slug == "fastapi"
    assert topic.intro_mdx.startswith("## 自定义导读")
    assert {post.status for post in posts} == {"draft"}
    assert {post.topic_order for post in posts} == {1, 2, 9}

    # 幂等:不加 --update 全部跳过
    assert cli.main(["import-topic", "--dir", str(directory)]) == 0
    assert "跳过 3" in capsys.readouterr().out


def test_cli_import_topic_publish_and_update(tmp_path, monkeypatch, capsys):
    settings = _settings(tmp_path)
    _prepare(settings.database_url)
    monkeypatch.setattr(cli, "Settings", lambda: settings)
    directory = _topic_dir(tmp_path)

    assert cli.main(["import-topic", "--dir", str(directory), "--publish"]) == 0
    _, posts = asyncio.run(_snapshot(settings.database_url))
    assert {post.status for post in posts} == {"published"}
    assert all(post.topic_id is not None for post in posts)
    first = next(post for post in posts if post.slug == "01-path-params")
    assert first.source_url is not None
    assert first.topic_part == "教程 - 用户指南"

    (directory / "01-path-params.mdx").write_text(
        CHAPTER_1.replace("title: 路径参数", "title: 路径参数(修订)"),
        encoding="utf-8",
    )
    assert (
        cli.main(
            [
                "import-topic",
                "--dir",
                str(directory),
                "--publish",
                "--update",
            ]
        )
        == 0
    )
    assert "更新 3" in capsys.readouterr().out
    _, posts = asyncio.run(_snapshot(settings.database_url))
    first = next(post for post in posts if post.slug == "01-path-params")
    assert first.title == "路径参数(修订)"


def test_cli_import_topic_errors(tmp_path, monkeypatch, capsys):
    settings = _settings(tmp_path)
    _prepare(settings.database_url)
    monkeypatch.setattr(cli, "Settings", lambda: settings)

    assert cli.main(["import-topic", "--dir", str(tmp_path / "nope")]) == 2

    directory = _topic_dir(tmp_path)
    (directory / "bad.mdx").write_text("没有 frontmatter", encoding="utf-8")
    assert cli.main(["import-topic", "--dir", str(directory)]) == 1
    assert "frontmatter" in capsys.readouterr().out


def test_cli_import_topic_dry_run(tmp_path, monkeypatch, capsys):
    settings = _settings(tmp_path)
    _prepare(settings.database_url)
    monkeypatch.setattr(cli, "Settings", lambda: settings)

    assert (
        cli.main(["import-topic", "--dir", str(_topic_dir(tmp_path)), "--dry-run"]) == 0
    )
    assert "章节 3 篇" in capsys.readouterr().out
