"""解析/生成 MDX:frontmatter 校验规则与 apps/blog/lib/blog/schema.ts 对齐。

- frontmatter 用 YAML,未加引号的 `date: 2026-01-02` 会被 PyYAML 解析成
  `datetime.date`,这里统一归一化成 ISO 字符串再交给 pydantic 校验;
- slug 等于文件名(与 apps/blog 的 posts.ts 一致),不读 frontmatter 里的 slug;
- 正文原样保存(服务端不渲染 MDX,渲染仍由 Next 做)。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from blog_service.schemas import SLUG_PATTERN, FrontmatterIn, clean_demo

FRONTMATTER_PATTERN = re.compile(r"^---\r?\n(.*?)\r?\n---\r?\n?", re.S)


class ParseError(ValueError):
    """单篇解析失败(带文件名,便于批量汇总)。"""

    def __init__(self, file: Path, message: str) -> None:
        super().__init__(f"{file.name}: {message}")
        self.file = file
        self.message = message


@dataclass(slots=True)
class ParsedPost:
    slug: str
    frontmatter: FrontmatterIn
    content: str
    draft: bool
    source: Path


def _plain(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return value


def parse_mdx(path: Path) -> ParsedPost:
    text = path.read_text(encoding="utf-8")
    match = FRONTMATTER_PATTERN.match(text)
    if match is None:
        raise ParseError(path, "缺少 frontmatter(文件必须以 --- 开头)")
    raw = yaml.safe_load(match.group(1))
    if not isinstance(raw, dict):
        raise ParseError(path, "frontmatter 必须是 YAML 映射")
    data = _plain(raw)
    draft = bool(data.pop("draft", False))
    slug = path.stem
    if not SLUG_PATTERN.match(slug):
        raise ParseError(path, f"文件名不是合法 slug:{slug}")
    try:
        frontmatter = FrontmatterIn.model_validate(data)
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()
        )
        raise ParseError(path, f"frontmatter 无效:{details}") from exc
    body = text[match.end() :].lstrip("\r\n")
    if not body.strip():
        raise ParseError(path, "正文不能为空")
    return ParsedPost(
        slug=slug,
        frontmatter=frontmatter,
        content=body,
        draft=draft,
        source=path,
    )


def load_posts(content_dir: Path) -> tuple[list[ParsedPost], list[ParseError]]:
    """解析目录下全部 .mdx;返回 (成功, 失败),失败不阻断其它文件。"""
    posts: list[ParsedPost] = []
    errors: list[ParseError] = []
    seen: dict[str, Path] = {}
    for path in sorted(content_dir.glob("*.mdx")):
        try:
            post = parse_mdx(path)
        except ParseError as exc:
            errors.append(exc)
            continue
        if post.slug in seen:
            errors.append(ParseError(path, f"slug 重复:{seen[post.slug].name}"))
            continue
        seen[post.slug] = path
        posts.append(post)
    return posts, errors


def dump_mdx(post: Any) -> str:
    """把数据库文章写成 MDX(frontmatter 字段顺序固定)。"""
    frontmatter: dict[str, Any] = {
        "title": post.title,
        "description": post.description,
        "date": post.published_on.isoformat(),
    }
    if post.updated_on is not None:
        frontmatter["updated"] = post.updated_on.isoformat()
    frontmatter["tags"] = [tag.name for tag in post.tags]
    if post.series is not None:
        frontmatter["series"] = post.series.name
        if post.series_order is not None:
            frontmatter["seriesOrder"] = post.series_order
    if post.lang != "mixed":
        frontmatter["lang"] = post.lang
    if getattr(post, "visibility", "public") != "public":
        frontmatter["visibility"] = post.visibility
    demo = clean_demo(post.demo)
    if demo:
        frontmatter["demo"] = demo
    if post.status != "published":
        frontmatter["draft"] = True
    header = yaml.safe_dump(
        frontmatter,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    ).strip()
    return f"---\n{header}\n---\n\n{post.body_mdx.lstrip()}"
