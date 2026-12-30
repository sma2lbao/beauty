"""xlsx 渲染:openpyxl 生成工作簿(多工作表 + 行数据)。"""

from __future__ import annotations

import io
import re
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from tool_service.services.documents.spec import DocumentError

_INVALID_SHEET_CHARS = re.compile(r"[\[\]:*?/\\]")
MAX_SHEET_TITLE = 31


def _sheet_title(raw: Any, index: int, used: set[str]) -> str:
    title = str(raw or "").strip()
    title = _INVALID_SHEET_CHARS.sub("_", title).strip("'") or f"Sheet{index + 1}"
    title = title[:MAX_SHEET_TITLE]
    candidate = title
    counter = 2
    while candidate.lower() in used:
        suffix = f" ({counter})"
        candidate = title[: MAX_SHEET_TITLE - len(suffix)] + suffix
        counter += 1
    used.add(candidate.lower())
    return candidate


def _cell_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def render(arguments: dict[str, Any]) -> bytes:
    raw_sheets = arguments.get("sheets")
    if not isinstance(raw_sheets, list) or not raw_sheets:
        raise DocumentError(
            "tool.invalid_args", "sheets 必须是非空数组", "至少提供一个工作表"
        )
    workbook = Workbook()
    workbook.remove(workbook.active)
    used_titles: set[str] = set()
    for index, sheet in enumerate(raw_sheets):
        if not isinstance(sheet, dict):
            raise DocumentError("tool.invalid_args", f"sheets[{index}] 必须是对象")
        title = _sheet_title(sheet.get("name"), index, used_titles)
        worksheet = workbook.create_sheet(title=title)
        rows = sheet.get("rows") or []
        if not isinstance(rows, list):
            raise DocumentError("tool.invalid_args", f"sheets[{index}].rows 必须是数组")
        widths: dict[int, int] = {}
        for row_index, row in enumerate(rows):
            if not isinstance(row, list):
                raise DocumentError(
                    "tool.invalid_args", f"sheets[{index}].rows[{row_index}] 必须是数组"
                )
            for col_index, cell in enumerate(row, start=1):
                value = _cell_value(cell)
                worksheet.cell(row=row_index + 1, column=col_index, value=value)
                if row_index == 0:
                    worksheet.cell(row=1, column=col_index).font = Font(bold=True)
                text = "" if value is None else str(value)
                widths[col_index] = max(widths.get(col_index, 8), len(text) + 2)
        if rows:
            worksheet.freeze_panes = "A2"
        for col_index, width in widths.items():
            worksheet.column_dimensions[get_column_letter(col_index)].width = min(
                48, max(8, width)
            )
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
