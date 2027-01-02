"""工作区清单 diff 与交付物匹配(纯函数,graph/services 共用)。

清单条目来自 workspace-service 的 manifest:每项至少含
``path`` / ``kind`` / ``size_bytes`` / ``modified``(全以 ``/workspace`` 开头)。
这里只做纯数据比较,不访问文件系统或网络。
"""

from __future__ import annotations

import fnmatch
import io
import posixpath
import zipfile
from typing import Any

#: 可回收交付物的扩展名 → content_type(与 sandbox_artifacts 同口径并扩展)
CONTENT_TYPE_BY_SUFFIX = {
    ".html": "text/html",
    ".htm": "text/html",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
    ".docx": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    ),
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    ),
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".json": "application/json",
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".css": "text/css",
    ".py": "text/x-python",
    ".ts": "text/typescript",
    ".tsx": "text/typescript",
    ".jsx": "text/javascript",
    ".sh": "text/x-shellscript",
    ".zip": "application/zip",
}

#: 默认忽略目录(manifest 服务端已过滤,这里再兜底一次)
IGNORE_SEGMENTS = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "__pycache__",
        ".cache",
        ".mypy_cache",
        ".pytest_cache",
        "dist",
        "build",
        ".next",
        "target",
    }
)


def workspace_rel(path: str) -> str:
    """把 /workspace/foo/bar 归一成 foo/bar;越界返回空串。"""
    text = str(path or "").replace("\\", "/")
    if text.startswith("/workspace/"):
        text = text[len("/workspace/") :]
    elif text == "/workspace":
        return ""
    text = text.lstrip("/")
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        return ""
    return "/".join(parts)


def content_type_for(filename: str) -> str | None:
    suffix = posixpath.splitext(filename)[1].lower()
    return CONTENT_TYPE_BY_SUFFIX.get(suffix)


def kind_for(content_type: str) -> str:
    base = content_type.split(";", 1)[0].strip().lower()
    if base in {"text/html", "application/xhtml+xml"}:
        return "html"
    if base.startswith("image/"):
        return "image"
    if base == "application/pdf":
        return "pdf"
    if base == (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    ):
        return "document"
    if base == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet":
        return "spreadsheet"
    if base == (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    ):
        return "presentation"
    if base == "text/markdown":
        return "markdown"
    return "file"


def expected_matches_path(expected: list[dict[str, Any]] | None, path: str) -> bool:
    """变更路径是否命中计划预期交付物(支持 glob 与 basename/suffix 匹配)。"""
    rel = workspace_rel(path)
    if not rel:
        return False
    base = posixpath.basename(rel)
    for item in expected or []:
        if not isinstance(item, dict):
            continue
        filename = str(item.get("filename") or "").strip()
        if not filename:
            continue
        filename = filename.replace("\\", "/").lstrip("./")
        if rel == filename or rel.endswith("/" + filename) or base == filename:
            return True
        if ("*" in filename or "?" in filename) and (
            fnmatch.fnmatch(rel, filename) or fnmatch.fnmatch(base, filename)
        ):
            return True
    return False


def is_ignored_path(path: str) -> bool:
    rel = workspace_rel(path)
    if not rel:
        return True
    return any(part in IGNORE_SEGMENTS for part in rel.split("/"))


def _is_manifest_file(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    if str(entry.get("kind") or "file") != "file":
        return False
    return bool(workspace_rel(str(entry.get("path") or "")))


def match_expected_deliverables(
    expected: list[dict[str, Any]] | None,
    changes: list[dict[str, Any]] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """返回 (已满足的预期项, 缺失的必选项)。"""
    satisfied: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    for item in expected or []:
        if not isinstance(item, dict):
            continue
        filename = str(item.get("filename") or "").strip()
        if filename:
            ok = any(
                change.get("change") != "deleted"
                and expected_matches_path([item], str(change.get("path") or ""))
                for change in (changes or [])
            )
        else:
            # 没有具体文件名:至少要有任一可回收变更才能满足
            ok = any(change.get("change") != "deleted" for change in (changes or []))
        if ok:
            satisfied.append(item)
        elif bool(item.get("required", True)):
            missing.append(item)
    return satisfied, missing


def diff_manifests(
    baseline: list[dict[str, Any]] | None,
    current: list[dict[str, Any]] | None,
    *,
    expected_deliverables: list[dict[str, Any]] | None = None,
    max_files: int = 50,
) -> list[dict[str, Any]]:
    """比较 baseline 与 current 两份文件清单,返回本轮变更列表。

    只看 kind=file、忽略目录外的文件;扩展名在白名单内或命中预期交付物的
    文件才进入交付候选(change != deleted)。同一路径按 size/modified 判定
    modified;baseline 有而 current 无记为 deleted。
    """
    base_map: dict[str, dict[str, Any]] = {}
    for item in baseline or []:
        if not _is_manifest_file(item):
            continue
        path = str(item.get("path"))
        if is_ignored_path(path):
            continue
        base_map[path] = item
    current_map: dict[str, dict[str, Any]] = {}
    for item in current or []:
        if not _is_manifest_file(item):
            continue
        path = str(item.get("path"))
        if is_ignored_path(path):
            continue
        current_map[path] = item

    changes: list[dict[str, Any]] = []
    for path, entry in current_map.items():
        rel = workspace_rel(path)
        base = base_map.get(path)
        if base is None:
            change = "added"
        elif base.get("size_bytes") != entry.get("size_bytes") or base.get(
            "modified"
        ) != entry.get("modified"):
            change = "modified"
        else:
            continue
        content_type = content_type_for(posixpath.basename(rel))
        expected_hit = expected_matches_path(expected_deliverables, path)
        if content_type is None and not expected_hit:
            continue
        changes.append(
            {
                "path": path,
                "rel": rel,
                "filename": posixpath.basename(rel),
                "change": change,
                "kind": kind_for(content_type) if content_type else "file",
                "content_type": content_type,
                "size_bytes": entry.get("size_bytes"),
                "modified": entry.get("modified"),
                "expected": expected_hit,
            }
        )
    for path in base_map:
        if path in current_map:
            continue
        if expected_matches_path(expected_deliverables, path):
            changes.append(
                {
                    "path": path,
                    "rel": workspace_rel(path),
                    "filename": posixpath.basename(path),
                    "change": "deleted",
                    "kind": "file",
                    "content_type": content_type_for(posixpath.basename(path)),
                    "size_bytes": None,
                    "modified": None,
                    "expected": True,
                }
            )
    changes.sort(key=lambda item: str(item["path"]))
    return changes[:max_files]


def validate_file_content(
    filename: str, content_type: str | None, data: bytes
) -> list[str]:
    """交付物基础格式校验:返回错误列表(空=通过)。"""
    errors: list[str] = []
    if not data:
        return [f"{filename} 内容为空"]
    lower = filename.lower()
    base = (content_type or "").split(";", 1)[0].strip().lower()
    if lower.endswith((".html", ".htm")) or base == "text/html":
        text = data.decode("utf-8", "replace").lower()
        if "<html" not in text and "<!doctype html" not in text:
            errors.append(f"{filename} 缺少 HTML 结构")
        if "</html>" not in text:
            errors.append(f"{filename} HTML 未闭合")
    elif lower.endswith(".svg") or base == "image/svg+xml":
        text = data.decode("utf-8", "replace").lower()
        if "<svg" not in text or "</svg>" not in text:
            errors.append(f"{filename} 不是完整 SVG")
    elif base == "image/png":
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            errors.append(f"{filename} PNG 魔数不正确")
    elif base == "image/jpeg":
        if not data.startswith(b"\xff\xd8"):
            errors.append(f"{filename} JPEG 魔数不正确")
    elif base == "image/gif":
        if not data.startswith((b"GIF87a", b"GIF89a")):
            errors.append(f"{filename} GIF 魔数不正确")
    elif base == "image/webp":
        if not (data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
            errors.append(f"{filename} WebP 魔数不正确")
    elif base == "application/pdf":
        if not data.startswith(b"%PDF-"):
            errors.append(f"{filename} PDF 魔数不正确")
    elif lower.endswith((".docx", ".xlsx", ".pptx")) or base in {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    }:
        required = (
            "word/document.xml"
            if lower.endswith(".docx") or "wordprocessingml" in base
            else "xl/workbook.xml"
            if lower.endswith(".xlsx") or "spreadsheetml" in base
            else "ppt/presentation.xml"
        )
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if required not in archive.namelist():
                    errors.append(f"{filename} 缺少 {required}")
        except zipfile.BadZipFile:
            errors.append(f"{filename} 不是合法的 Office 文档")
    elif lower.endswith(
        (".md", ".markdown", ".txt", ".csv", ".json")
    ) or base.startswith("text/"):
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            errors.append(f"{filename} 不是合法 UTF-8 文本")
    return errors
