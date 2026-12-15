"""解析专题目录:topic.yml + 章节 markdown。

目录约定(单一专题):

    <dir>/topic.yml          # 专题元信息;intro/date/tags 是导入器专用键
    <dir>/intro.mdx          # 可选,导读(优先于 topic.yml 的 intro)
    <dir>/01-xxx.mdx         # 章节;frontmatter 必填 title
    <dir>/part-a/01-yyy.mdx  # 可选一层子目录,子目录名作为 topic_part

章节 frontmatter(除 title 外都可省略):

    ---
    title: 路径参数
    description: 可选,缺省从正文首段截取
    part: 教程 - 用户指南
    order: 3
    sourceUrl: https://fastapi.tiangolo.com/tutorial/path-params/
    tags: [fastapi]
    date: 2026-12-06
    slug: custom-slug
    draft: true
    ---

slug 缺省由文件路径推导(非字母数字折成连字符);order 缺省取文件名数字前缀,
再缺省按文件顺序;part 缺省取所在子目录名。解析规则与 apps/blog 的 slug 校验一致。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field, ValidationError, field_validator

from blog_service.importer.mdx import FRONTMATTER_PATTERN, ParseError, _plain
from blog_service.schemas import (
    SLUG_PATTERN,
    APIModel,
    _check_date,
    _check_http_url,
    _check_tags,
    _check_topic_slug,
)
from blog_service.schemas_topics import TopicCreate

CHAPTER_SUFFIXES = (".md", ".mdx")
RESERVED_NAMES = frozenset({"topic.yml", "topic.yaml", "intro.md", "intro.mdx"})


class ChapterFrontmatter(APIModel):
    """章节 frontmatter:只放导入器需要的字段,最终再组装成 PostCreate。"""

    title: str = Field(min_length=1, max_length=80)
    description: str | None = Field(default=None, min_length=1, max_length=200)
    date: str | None = None
    tags: list[str] | None = Field(default=None, min_length=1, max_length=6)
    part: str | None = Field(default=None, min_length=1, max_length=80)
    order: int | None = Field(default=None, ge=1)
    slug: str | None = Field(default=None, min_length=1, max_length=120)
    sourceUrl: str | None = Field(default=None, min_length=1, max_length=500)
    draft: bool = False
    visibility: Literal["public", "private"] = "public"

    @field_validator("date")
    @classmethod
    def _validate_chapter_date(cls, value: str | None) -> str | None:
        return None if value is None else _check_date(value)

    @field_validator("tags")
    @classmethod
    def _validate_chapter_tags(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else _check_tags(value)

    @field_validator("slug")
    @classmethod
    def _validate_chapter_slug(cls, value: str | None) -> str | None:
        return _check_topic_slug(value)

    @field_validator("sourceUrl")
    @classmethod
    def _validate_chapter_source(cls, value: str | None) -> str | None:
        return _check_http_url(value)

    @field_validator("part")
    @classmethod
    def _validate_chapter_part(cls, value: str | None) -> str | None:
        if value is not None and ("/" in value or "\\" in value):
            raise ValueError("分部名不能包含斜杠")
        return value


@dataclass(slots=True)
class ParsedChapter:
    slug: str
    title: str
    description: str
    date: str
    tags: list[str]
    part: str | None
    order: int
    source_url: str | None
    draft: bool
    visibility: str
    content: str
    source: Path


@dataclass(slots=True)
class ParsedTopic:
    manifest: TopicCreate
    intro: str
    chapters: list[ParsedChapter] = field(default_factory=list)
    source: Path | None = None


def _chapter_paths(root: Path) -> list[Path]:
    paths: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in CHAPTER_SUFFIXES:
            continue
        relative = path.relative_to(root)
        if path.name in RESERVED_NAMES or path.name.startswith(("_", ".")):
            continue
        if any(part.startswith(".") for part in relative.parts):
            continue
        paths.append(path)
    return paths


def _slug_for(path: Path, root: Path) -> str:
    relative = path.relative_to(root).with_suffix("")
    raw = "-".join(part for part in relative.parts if part)
    return re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")


def _part_for(path: Path, root: Path) -> str | None:
    relative = path.relative_to(root)
    return relative.parts[0] if len(relative.parts) > 1 else None


def _order_for(path: Path, fallback: int) -> int:
    match = re.match(r"^(\d+)[-_ ]", path.stem)
    return int(match.group(1)) if match is not None else fallback


def _derive_description(content: str) -> str:
    """取正文第一个非标题/代码/列表段落,去掉行内标记后截断 200 字。"""
    for block in re.split(r"\n\s*\n", content):
        text = " ".join(block.split())
        if not text or text.startswith(("#", "```", "|", ">", "- ", "* ", "!")):
            continue
        text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
        text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
        text = re.sub(r"[`*_~]", "", text).strip()
        if text:
            return text[:200]
    return ""


def _parse_chapter(
    path: Path,
    root: Path,
    index: int,
    *,
    default_date: str,
    default_tags: list[str],
) -> ParsedChapter:
    text = path.read_text(encoding="utf-8")
    match = FRONTMATTER_PATTERN.match(text)
    if match is None:
        raise ParseError(path, "缺少 frontmatter(文件必须以 --- 开头)")
    raw = _plain(yaml.safe_load(match.group(1)))
    if not isinstance(raw, dict):
        raise ParseError(path, "frontmatter 必须是 YAML 映射")
    try:
        meta = ChapterFrontmatter.model_validate(raw)
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()
        )
        raise ParseError(path, f"frontmatter 无效:{details}") from exc

    body = text[match.end() :].lstrip("\r\n")
    if not body.strip():
        raise ParseError(path, "正文不能为空")

    slug = meta.slug or _slug_for(path, root)
    if not slug or not SLUG_PATTERN.match(slug):
        raise ParseError(path, f"无法从路径推导合法 slug:{slug!r}")

    description = meta.description or _derive_description(body) or meta.title
    return ParsedChapter(
        slug=slug,
        title=meta.title,
        description=description[:200],
        date=meta.date or default_date,
        tags=meta.tags or list(default_tags),
        part=meta.part or _part_for(path, root),
        order=meta.order or _order_for(path, index),
        source_url=meta.sourceUrl,
        draft=meta.draft,
        visibility=meta.visibility,
        content=body,
        source=path,
    )


def load_topic(directory: Path) -> tuple[ParsedTopic | None, list[ParseError]]:
    """解析一个专题目录;manifest 失败返回 None,章节失败保留其余章节。"""
    errors: list[ParseError] = []
    manifest_path = next(
        (
            directory / name
            for name in ("topic.yml", "topic.yaml")
            if (directory / name).is_file()
        ),
        None,
    )
    if manifest_path is None:
        return None, [ParseError(directory / "topic.yml", "缺少 topic.yml")]

    try:
        raw = _plain(yaml.safe_load(manifest_path.read_text(encoding="utf-8")))
    except yaml.YAMLError as exc:
        return None, [ParseError(manifest_path, f"YAML 解析失败:{exc}")]
    if not isinstance(raw, dict):
        return None, [ParseError(manifest_path, "topic.yml 必须是 YAML 映射")]

    intro = raw.pop("intro", "") or ""
    default_date = raw.pop("date", None) or date.today().isoformat()
    default_tags = raw.pop("tags", None) or []

    try:
        _check_date(default_date)
        _check_tags(default_tags)
    except ValueError as exc:
        return None, [ParseError(manifest_path, str(exc))]

    try:
        manifest = TopicCreate.model_validate(raw)
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()
        )
        return None, [ParseError(manifest_path, f"topic.yml 无效:{details}")]

    intro_path = next(
        (
            directory / name
            for name in ("intro.mdx", "intro.md")
            if (directory / name).is_file()
        ),
        None,
    )
    if intro_path is not None:
        intro = intro_path.read_text(encoding="utf-8").strip()

    tags = default_tags or [manifest.slug]
    chapters: list[ParsedChapter] = []
    seen: dict[str, Path] = {}
    for index, path in enumerate(_chapter_paths(directory), start=1):
        try:
            chapter = _parse_chapter(
                path,
                directory,
                index,
                default_date=default_date,
                default_tags=tags,
            )
        except ParseError as exc:
            errors.append(exc)
            continue
        if chapter.slug in seen:
            errors.append(ParseError(path, f"slug 重复:{seen[chapter.slug].name}"))
            continue
        seen[chapter.slug] = path
        chapters.append(chapter)

    return (
        ParsedTopic(
            manifest=manifest,
            intro=intro,
            chapters=chapters,
            source=manifest_path,
        ),
        errors,
    )
