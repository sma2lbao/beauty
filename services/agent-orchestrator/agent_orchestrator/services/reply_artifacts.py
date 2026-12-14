"""正文代码块兜底提取:模型没写工作区文件、但把完整成品贴在回复里时,
至少保证用户能拿到可预览/下载的 artifact(source=reply)。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any

MAX_BYTES = 5 * 1024 * 1024
_FENCE_RE = re.compile(r"```([A-Za-z0-9_+-]*)\s*\n(.*?)```", re.DOTALL)


@dataclass(frozen=True)
class ReplyArtifact:
    filename: str
    content_type: str
    kind: str
    data: bytes

    @property
    def title(self) -> str:
        stem = self.filename.rsplit(".", 1)[0]
        return stem or self.filename


def _filename_for(
    expected: list[dict[str, Any]] | None,
    kind: str,
    default: str,
) -> str:
    for item in expected or []:
        if not isinstance(item, dict):
            continue
        filename = str(item.get("filename") or "").strip().replace("\\", "/")
        if not filename or "*" in filename:
            continue
        item_kind = str(item.get("kind") or "")
        if item_kind == kind or (
            kind == "html" and filename.lower().endswith((".html", ".htm"))
        ):
            return filename.lstrip("./").rsplit("/", 1)[-1] or default
    return default


def extract_reply_artifact(
    text: str | None,
    *,
    expected_deliverables: list[dict[str, Any]] | None = None,
) -> ReplyArtifact | None:
    """仅当正文恰好有一个完整 fenced 代码块且是完整 HTML/SVG 时返回。"""
    if not text:
        return None
    blocks = _FENCE_RE.findall(text)
    if len(blocks) != 1:
        return None
    language, body = blocks[0]
    content = body.strip()
    if not content:
        return None
    data = content.encode("utf-8")
    if len(data) > MAX_BYTES:
        return None
    lang = language.strip().lower()
    lower = content.lower()
    if (
        "html" in lang
        and ("<html" in lower or "<!doctype html" in lower)
        and "</html>" in lower
    ):
        filename = _filename_for(expected_deliverables, "html", "artifact.html")
        return ReplyArtifact(filename, "text/html", "html", data)
    if lang == "svg" or ("<svg" in lower and "</svg>" in lower):
        filename = _filename_for(expected_deliverables, "image", "artifact.svg")
        return ReplyArtifact(filename, "image/svg+xml", "image", data)
    return None


def reply_source_url(data: bytes) -> str:
    return "reply:" + hashlib.sha256(data).hexdigest()[:16]
