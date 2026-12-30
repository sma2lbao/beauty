"""pdf 渲染:reportlab 生成 A4 PDF(内置中文 CID 字体,标题/段落/列表/表格)。"""

from __future__ import annotations

import io
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.platypus import (
    ListFlowable,
    ListItem,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from tool_service.services.documents.spec import normalize_blocks

FONT_NAME = "STSong-Light"
_FONT_REGISTERED = False


def _ensure_font() -> None:
    global _FONT_REGISTERED
    if not _FONT_REGISTERED:
        pdfmetrics.registerFont(UnicodeCIDFont(FONT_NAME))
        _FONT_REGISTERED = True


def _style(name: str, size: float, *, leading: float | None = None) -> ParagraphStyle:
    return ParagraphStyle(
        name,
        fontName=FONT_NAME,
        fontSize=size,
        leading=leading or size * 1.5,
        spaceAfter=size * 0.5,
        wordWrap="CJK",
    )


TITLE_STYLE = _style("DocTitle", 22, leading=30)
HEADING_STYLES = {
    1: _style("Heading1", 16),
    2: _style("Heading2", 14),
    3: _style("Heading3", 12.5),
    4: _style("Heading4", 11.5),
}
BODY_STYLE = _style("Body", 10.5)
BULLET_STYLE = _style("Bullet", 10.5)
TABLE_STYLE = _style("TableCell", 9, leading=12)


def _paragraph_text(text: str) -> str:
    return escape(text).replace("\n", "<br/>")


def render(arguments: dict[str, Any]) -> bytes:
    _ensure_font()
    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=str(arguments.get("title") or "document"),
    )
    flowables: list[Any] = []
    title = arguments.get("title")
    if isinstance(title, str) and title.strip():
        flowables.append(Paragraph(_paragraph_text(title.strip()), TITLE_STYLE))
        flowables.append(Spacer(1, 4 * mm))
    for block in normalize_blocks(arguments):
        kind = block["type"]
        if kind == "heading":
            flowables.append(
                Paragraph(
                    _paragraph_text(block["text"]),
                    HEADING_STYLES.get(block["level"], HEADING_STYLES[4]),
                )
            )
        elif kind == "paragraph":
            flowables.append(Paragraph(_paragraph_text(block["text"]), BODY_STYLE))
        elif kind == "bullets":
            items = [
                ListItem(Paragraph(_paragraph_text(item), BULLET_STYLE))
                for item in block["items"]
            ]
            flowables.append(
                ListFlowable(
                    items,
                    bulletType="bullet",
                    start="•",
                    leftIndent=14,
                )
            )
            flowables.append(Spacer(1, 2 * mm))
        elif kind == "table":
            flowables.append(_table(block["rows"], document.width))
            flowables.append(Spacer(1, 3 * mm))
    document.build(flowables)
    return buffer.getvalue()


def _table(rows: list[list[str]], available_width: float) -> Table:
    columns = len(rows[0])
    data = [
        [Paragraph(_paragraph_text(cell), TABLE_STYLE) for cell in row] for row in rows
    ]
    table = Table(
        data,
        colWidths=[available_width / columns] * columns,
        repeatRows=1,
    )
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#c0c4cc")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef1f5")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return table
