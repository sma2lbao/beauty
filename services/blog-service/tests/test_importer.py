from __future__ import annotations

from types import SimpleNamespace

import pytest
from blog_service.importer.mdx import ParseError, dump_mdx, load_posts, parse_mdx


def _write(tmp_path, name: str, body: str):
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


VALID = """---
title: Hello
description: 一篇测试文章
date: 2026-01-02
tags:
  - ts
series: demo
seriesOrder: 2
demo:
  repo: beauty
  language: typescript
---

# 标题

正文。
"""


def test_parse_frontmatter_and_unquoted_date(tmp_path):
    path = _write(tmp_path, "hello.mdx", VALID)
    post = parse_mdx(path)
    assert post.slug == "hello"
    assert post.frontmatter.date == "2026-01-02"
    assert post.frontmatter.series_order == 2
    assert post.frontmatter.demo.language == "typescript"
    assert post.draft is False
    assert post.content.startswith("# 标题")


def test_draft_flag(tmp_path):
    path = _write(tmp_path, "wip.mdx", VALID.replace("tags:", "draft: true\ntags:"))
    assert parse_mdx(path).draft is True


def test_missing_frontmatter(tmp_path):
    path = _write(tmp_path, "bad.mdx", "# 没有 frontmatter")
    with pytest.raises(ParseError, match="缺少 frontmatter"):
        parse_mdx(path)


def test_invalid_frontmatter(tmp_path):
    path = _write(
        tmp_path,
        "bad.mdx",
        "---\ntitle: ''\ndescription: x\ndate: 2026-01-02\ntags: [a]\n---\nbody",
    )
    with pytest.raises(ParseError, match="frontmatter 无效"):
        parse_mdx(path)


def test_invalid_slug(tmp_path):
    path = _write(tmp_path, "Bad_Slug.mdx", VALID)
    with pytest.raises(ParseError, match="slug"):
        parse_mdx(path)


def test_load_posts_collects_errors(tmp_path):
    _write(tmp_path, "good.mdx", VALID)
    _write(tmp_path, "bad.mdx", "no frontmatter")
    posts, errors = load_posts(tmp_path)
    assert [post.slug for post in posts] == ["good"]
    assert len(errors) == 1


def test_dump_mdx_roundtrip(tmp_path):
    tag = SimpleNamespace(name="ts")
    series = SimpleNamespace(name="demo")
    post = SimpleNamespace(
        title="Hello",
        description="描述",
        published_on=__import__("datetime").date(2026, 1, 2),
        updated_on=None,
        tags=[tag],
        series=series,
        series_order=2,
        lang="ts",
        demo={"repo": "beauty"},
        status="published",
        body_mdx="# 标题\n\n正文。",
    )
    text = dump_mdx(post)
    path = _write(tmp_path, "hello.mdx", text)
    parsed = parse_mdx(path)
    assert parsed.frontmatter.title == "Hello"
    assert parsed.frontmatter.series_order == 2
    assert parsed.content.startswith("# 标题")


def test_dump_mdx_drops_null_demo_fields(tmp_path):
    post = SimpleNamespace(
        title="Hello",
        description="描述",
        published_on=__import__("datetime").date(2026, 1, 2),
        updated_on=None,
        tags=[SimpleNamespace(name="ts")],
        series=None,
        series_order=None,
        lang="mixed",
        demo={"repo": "beauty", "commit": None, "live": None},
        status="published",
        body_mdx="# 标题\n\n正文。",
    )
    text = dump_mdx(post)
    assert "commit: null" not in text
    assert "demo:" in text
    assert "repo: beauty" in text
