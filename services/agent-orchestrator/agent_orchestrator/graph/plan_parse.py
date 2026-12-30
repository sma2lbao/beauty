"""计划 Markdown 解析:验收标准与预期交付物。

计划节点只产出一份人类可编辑的 Markdown;这里把其中的「## 验收标准」与
「## 预期交付物」段解析成结构化字段,供 run 持久化、验收判定与返工反馈共用。
解析是纯函数:格式异常按行降级,绝不因某一行不合法让整次计划失败。
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass
from typing import Any

#: 预期交付物类型白名单;未知类型按文件名后缀推断,再兜底为 file。
DELIVERABLE_KINDS = (
    "html",
    "image",
    "pdf",
    "markdown",
    "document",
    "spreadsheet",
    "presentation",
    "code",
    "file",
)

MAX_ITEMS = 50
MAX_TEXT_CHARS = 500
MAX_FILENAME_CHARS = 255

_HEADING_RE = re.compile(r"^(#{1,6})\s*(.+?)\s*#*\s*$")
_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s*)?(.+?)\s*$")
_MARKER_RE = re.compile(
    r"^(?:\[(必选|可选|required|optional)\]|【(必选|可选)】)\s*",
    re.IGNORECASE,
)
_PLACEHOLDER_RE = re.compile(r"^[（(].*[)）]$")
_FILENAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]*$")

_CRITERIA_HEADINGS = frozenset({"验收标准", "acceptance criteria"})
_DELIVERABLE_HEADINGS = frozenset(
    {"预期交付物", "交付物", "deliverables", "expected deliverables"}
)

_KIND_BY_SUFFIX = {
    ".html": "html",
    ".htm": "html",
    ".svg": "image",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".gif": "image",
    ".webp": "image",
    ".pdf": "pdf",
    ".md": "markdown",
    ".markdown": "markdown",
    ".doc": "document",
    ".docx": "document",
    ".xls": "spreadsheet",
    ".xlsx": "spreadsheet",
    ".ppt": "presentation",
    ".pptx": "presentation",
    ".csv": "document",
    ".py": "code",
    ".js": "code",
    ".mjs": "code",
    ".cjs": "code",
    ".ts": "code",
    ".tsx": "code",
    ".jsx": "code",
    ".css": "code",
    ".sh": "code",
    ".json": "code",
    ".yml": "code",
    ".yaml": "code",
    ".toml": "code",
    ".zip": "file",
}


@dataclass(frozen=True)
class ExpectedDeliverable:
    """计划声明的预期交付物。"""

    filename: str | None = None
    kind: str = "file"
    description: str = ""
    required: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "kind": self.kind,
            "description": self.description,
            "required": self.required,
        }


def _clean_heading(title: str) -> str:
    return title.strip().strip(":：").strip().lower()


def _section_lines(markdown: str, headings: frozenset[str]) -> list[str]:
    """取指定标题下的正文(到下一个同级或更高级标题为止)。"""
    lines: list[str] = []
    in_section = False
    section_level = 0
    for raw in (markdown or "").splitlines():
        heading = _HEADING_RE.match(raw)
        if heading:
            level = len(heading.group(1))
            title = _clean_heading(heading.group(2))
            if in_section and level <= section_level:
                in_section = False
            if not in_section and title in headings:
                in_section = True
                section_level = level
            continue
        if in_section:
            lines.append(raw)
    return lines


def _item_texts(lines: list[str]) -> list[str]:
    texts: list[str] = []
    for raw in lines:
        match = _ITEM_RE.match(raw)
        if not match:
            continue
        text = match.group(1).strip()
        if not text or _PLACEHOLDER_RE.match(text):
            continue
        texts.append(text[:MAX_TEXT_CHARS])
    return texts


def parse_acceptance_criteria(markdown: str) -> list[str]:
    """解析「## 验收标准」下的清单项(保序去重)。"""
    criteria: list[str] = []
    seen: set[str] = set()
    for text in _item_texts(_section_lines(markdown or "", _CRITERIA_HEADINGS)):
        key = " ".join(text.split())
        if not key or key in seen:
            continue
        seen.add(key)
        criteria.append(text)
        if len(criteria) >= MAX_ITEMS:
            break
    return criteria


def _clean_filename(raw: str | None) -> str | None:
    if not raw:
        return None
    text = raw.strip().strip("`'\"")
    text = text.replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    if text.startswith("/workspace/"):
        text = text[len("/workspace/") :]
    if not text or text.startswith("/") or "\x00" in text:
        return None
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        return None
    clean = "/".join(parts)
    if len(clean) > MAX_FILENAME_CHARS:
        return None
    return clean


def _looks_like_filename(text: str) -> bool:
    if not text or " " in text:
        return False
    return bool(_FILENAME_RE.match(text)) and (
        posixpath.splitext(text)[1].lower() in _KIND_BY_SUFFIX or "." in text
    )


def _infer_kind(filename: str | None) -> str:
    if not filename:
        return "file"
    suffix = posixpath.splitext(filename)[1].lower()
    return _KIND_BY_SUFFIX.get(suffix, "file")


def _normalize_kind(raw: str | None, filename: str | None) -> str:
    candidate = (raw or "").strip().strip("`'\"").lower()
    if candidate in DELIVERABLE_KINDS:
        return candidate
    inferred = _infer_kind(filename)
    return inferred if inferred != "file" else "file"


def _parse_deliverable_item(raw: str) -> ExpectedDeliverable | None:
    text = raw.strip()
    if not text or _PLACEHOLDER_RE.match(text):
        return None
    required = True
    marker = _MARKER_RE.match(text)
    if marker:
        label = (marker.group(1) or marker.group(2) or "").lower()
        required = label in {"必选", "required"}
        text = text[marker.end() :].strip()
    if not text:
        return None
    parts = [part.strip() for part in text.split("|")]
    filename: str | None = None
    kind: str | None = None
    description = ""
    if len(parts) >= 3:
        filename = _clean_filename(parts[0])
        kind = parts[1]
        description = " | ".join(parts[2:]).strip()
    elif len(parts) == 2:
        filename = _clean_filename(parts[0])
        second = parts[1].strip()
        if second.lower() in DELIVERABLE_KINDS:
            kind = second
        else:
            description = second
    else:
        token = parts[0]
        if _looks_like_filename(token):
            filename = _clean_filename(token)
        else:
            description = token
            tokens = token.split(maxsplit=1)
            if tokens and _looks_like_filename(tokens[0]):
                filename = _clean_filename(tokens[0])
                description = tokens[1].strip() if len(tokens) > 1 else ""
    if filename is None and description:
        tokens = description.split(maxsplit=1)
        if tokens and _looks_like_filename(tokens[0]):
            filename = _clean_filename(tokens[0])
            description = tokens[1].strip() if len(tokens) > 1 else ""
    if filename is None and kind is None and not description:
        return None
    return ExpectedDeliverable(
        filename=filename,
        kind=_normalize_kind(kind, filename),
        description=description[:MAX_TEXT_CHARS],
        required=required,
    )


def parse_expected_deliverables(markdown: str) -> list[ExpectedDeliverable]:
    """解析「## 预期交付物」下的清单项(保序去重)。"""
    items: list[ExpectedDeliverable] = []
    seen: set[tuple[str, str, str]] = set()
    for text in _item_texts(_section_lines(markdown or "", _DELIVERABLE_HEADINGS)):
        parsed = _parse_deliverable_item(text)
        if parsed is None:
            continue
        key = (parsed.filename or "", parsed.kind, parsed.description)
        if key in seen:
            continue
        seen.add(key)
        items.append(parsed)
        if len(items) >= MAX_ITEMS:
            break
    return items


def parse_plan_markdown(
    markdown: str,
) -> tuple[list[str], list[ExpectedDeliverable]]:
    """一次解析计划的验收标准与预期交付物。"""
    return (
        parse_acceptance_criteria(markdown),
        parse_expected_deliverables(markdown),
    )


def merge_acceptance_criteria(
    existing: list[str] | None, parsed: list[str] | None
) -> list[str]:
    """显式 criteria 在前,计划解析 criteria 去重追加,累计上限 MAX_ITEMS。"""
    merged: list[str] = []
    seen: set[str] = set()
    for source in (existing or [], parsed or []):
        for raw in source:
            text = str(raw).strip()[:MAX_TEXT_CHARS]
            key = " ".join(text.split())
            if not key or key in seen:
                continue
            seen.add(key)
            merged.append(text)
            if len(merged) >= MAX_ITEMS:
                return merged
    return merged


def sanitize_expected_deliverables(
    raw: Any,
) -> list[dict[str, Any]]:
    """把状态/接口里的预期交付物归一成安全可落库的 dict 列表。"""
    if not isinstance(raw, list):
        return []
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for item in raw:
        if isinstance(item, ExpectedDeliverable):
            deliverable = item
        elif isinstance(item, dict):
            filename = _clean_filename(item.get("filename"))
            description = str(item.get("description") or "").strip()[:MAX_TEXT_CHARS]
            deliverable = ExpectedDeliverable(
                filename=filename,
                kind=_normalize_kind(str(item.get("kind") or ""), filename or None),
                description=description,
                required=bool(item.get("required", True)),
            )
        else:
            continue
        key = (
            deliverable.filename or "",
            deliverable.kind,
            deliverable.description,
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(deliverable.as_dict())
        if len(result) >= MAX_ITEMS:
            break
    return result
