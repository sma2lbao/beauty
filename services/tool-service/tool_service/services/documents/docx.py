"""docx 渲染:python-docx 生成 Word 文档(标题/段落/项目符号/表格)。"""

from __future__ import annotations

import contextlib
import io
from typing import Any

from docx import Document
from docx.shared import Pt

from tool_service.services.documents.spec import normalize_blocks


def render(arguments: dict[str, Any]) -> bytes:
    document = Document()
    title = arguments.get("title")
    if isinstance(title, str) and title.strip():
        document.add_heading(title.strip(), level=0)
    for block in normalize_blocks(arguments):
        kind = block["type"]
        if kind == "heading":
            document.add_heading(block["text"], level=block["level"])
        elif kind == "paragraph":
            paragraph = document.add_paragraph(block["text"])
            for run in paragraph.runs:
                run.font.size = Pt(11)
        elif kind == "bullets":
            for item in block["items"]:
                document.add_paragraph(item, style="List Bullet")
        elif kind == "table":
            _add_table(document, block["rows"])
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _add_table(document: Any, rows: list[list[str]]) -> None:
    table = document.add_table(rows=len(rows), cols=len(rows[0]))
    # 模板缺少 Table Grid 样式时退化成无边框表格,不阻断生成
    with contextlib.suppress(KeyError, ValueError):
        table.style = "Table Grid"
    for row_index, row in enumerate(rows):
        for col_index, text in enumerate(row):
            cell = table.cell(row_index, col_index)
            cell.text = text
            if row_index == 0:
                for paragraph in cell.paragraphs:
                    for run in paragraph.runs:
                        run.bold = True


__all__ = ["render"]
