from __future__ import annotations

import asyncio

from blog_service import cli
from blog_service.core.config import Settings
from database.base import Base
from database.session import create_session_factory

PUBLISHED = """---
title: 已发布
description: 第一版
date: 2026-01-02
tags: [ts]
---

# 正文
"""

DRAFT = """---
title: 草稿
description: 还没写完
date: 2026-01-03
tags: [python]
draft: true
---

# 草稿正文
"""


def _settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        database_url=f"sqlite+aiosqlite:///{tmp_path}/cli.db",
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


def _content(tmp_path):
    content = tmp_path / "content"
    content.mkdir()
    (content / "published.mdx").write_text(PUBLISHED, encoding="utf-8")
    (content / "draft.mdx").write_text(DRAFT, encoding="utf-8")
    return content


def test_import_then_export(tmp_path, monkeypatch, capsys):
    settings = _settings(tmp_path)
    _prepare(settings.database_url)
    monkeypatch.setattr(cli, "Settings", lambda: settings)
    content = _content(tmp_path)

    assert cli.main(["import", "--content-dir", str(content)]) == 0
    first = capsys.readouterr().out
    assert "新建 2" in first

    # 幂等:不加 --update 时重跑全部跳过
    assert cli.main(["import", "--content-dir", str(content)]) == 0
    assert "跳过 2" in capsys.readouterr().out

    out = tmp_path / "out"
    assert cli.main(["export", "--output-dir", str(out)]) == 0
    exported = (out / "draft.mdx").read_text(encoding="utf-8")
    assert "draft: true" in exported
    assert (out / "published.mdx").exists()


def test_import_update(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    _prepare(settings.database_url)
    monkeypatch.setattr(cli, "Settings", lambda: settings)
    content = _content(tmp_path)
    assert cli.main(["import", "--content-dir", str(content)]) == 0

    (content / "published.mdx").write_text(
        PUBLISHED.replace("title: 已发布", "title: 改过的标题"), encoding="utf-8"
    )
    assert cli.main(["import", "--content-dir", str(content), "--update"]) == 0

    out = tmp_path / "out"
    assert cli.main(["export", "--output-dir", str(out)]) == 0
    assert "改过的标题" in (out / "published.mdx").read_text(encoding="utf-8")


def test_import_dry_run_and_errors(tmp_path, monkeypatch, capsys):
    settings = _settings(tmp_path)
    _prepare(settings.database_url)
    monkeypatch.setattr(cli, "Settings", lambda: settings)
    content = _content(tmp_path)

    assert cli.main(["import", "--content-dir", str(content), "--dry-run"]) == 0
    assert "解析完成:2 篇通过" in capsys.readouterr().out

    (content / "bad.mdx").write_text("没有 frontmatter", encoding="utf-8")
    assert cli.main(["import", "--content-dir", str(content)]) == 1
    assert "frontmatter" in capsys.readouterr().out

    assert cli.main(["import", "--content-dir", str(tmp_path / "nope")]) == 2
