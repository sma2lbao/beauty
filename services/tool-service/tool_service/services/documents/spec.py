"""文档内容的校验与归一:错误类型 + docx/pdf 共用的结构化块。"""

from __future__ import annotations

from typing import Any


class DocumentError(Exception):
    """可预期的生成错误:转成工具错误信封。"""

    def __init__(self, code: str, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint


def normalize_blocks(arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """校验并归一 blocks:heading/paragraph/bullets/table 四种块。"""
    raw = arguments.get("blocks")
    if not isinstance(raw, list) or not raw:
        raise DocumentError(
            "tool.invalid_args", "blocks 必须是非空数组", "至少提供一个内容块"
        )
    blocks: list[dict[str, Any]] = []
    for index, block in enumerate(raw):
        if not isinstance(block, dict):
            raise DocumentError("tool.invalid_args", f"blocks[{index}] 必须是对象")
        kind = str(block.get("type") or "")
        if kind == "heading":
            text = _require_text(block.get("text"), f"blocks[{index}].text")
            level = block.get("level", 1)
            if not isinstance(level, int) or isinstance(level, bool):
                level = 1
            blocks.append(
                {"type": "heading", "text": text, "level": max(1, min(4, level))}
            )
        elif kind == "paragraph":
            blocks.append(
                {
                    "type": "paragraph",
                    "text": _require_text(block.get("text"), f"blocks[{index}].text"),
                }
            )
        elif kind == "bullets":
            items = block.get("items")
            if not isinstance(items, list) or not items:
                raise DocumentError(
                    "tool.invalid_args", f"blocks[{index}].items 必须是非空数组"
                )
            blocks.append(
                {
                    "type": "bullets",
                    "items": [
                        _require_text(item, f"blocks[{index}].items[{i}]")
                        for i, item in enumerate(items)
                    ],
                }
            )
        elif kind == "table":
            rows = _normalize_table_rows(block.get("rows"), f"blocks[{index}].rows")
            blocks.append({"type": "table", "rows": rows})
        else:
            raise DocumentError(
                "tool.invalid_args",
                f"blocks[{index}].type 不支持:{kind or '(空)'}",
                "可用类型:heading / paragraph / bullets / table",
            )
    return blocks


def _require_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DocumentError("tool.invalid_args", f"{field} 必须是非空字符串")
    return value


def _normalize_table_rows(raw: Any, field: str) -> list[list[str]]:
    if not isinstance(raw, list) or not raw:
        raise DocumentError("tool.invalid_args", f"{field} 必须是非空数组")
    rows: list[list[str]] = []
    width = 0
    for row_index, row in enumerate(raw):
        if not isinstance(row, list):
            raise DocumentError("tool.invalid_args", f"{field}[{row_index}] 必须是数组")
        cells = [_cell_text(cell) for cell in row]
        width = max(width, len(cells))
        rows.append(cells)
    if width == 0:
        raise DocumentError("tool.invalid_args", f"{field} 至少要有一列")
    return [row + [""] * (width - len(row)) for row in rows]


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    return str(value)
