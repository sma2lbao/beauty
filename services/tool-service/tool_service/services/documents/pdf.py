"""pdf 渲染:纯标准库生成 A4 PDF(中文走 Adobe-GB1 预定义 CID 字体)。

不依赖 reportlab/Pillow:直接写 PDF 1.4 对象(目录/页树/Type0 字体/内容流),
文本用 UniGB-UCS2-H 编码(UTF-16BE 十六进制字符串),字体名 STSong-Light
由阅读器按标准中文 CID 字体替换。支持标题/段落/项目符号/表格与自动分页。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from tool_service.services.documents.spec import normalize_blocks

PAGE_WIDTH = 595.28
PAGE_HEIGHT = 841.89
MARGIN = 51.0  # 18mm
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN
LINE_HEIGHT_FACTOR = 1.5

FONT_NAME = "STSong-Light"

TITLE_SIZE = 22.0
HEADING_SIZES = {1: 16.0, 2: 14.0, 3: 12.5, 4: 11.5}
BODY_SIZE = 10.5
TABLE_SIZE = 9.0

_TOKEN_RE = re.compile(r"[A-Za-z0-9_.,:;!?%+\-/@#&'\"]+|\s+|.", re.S)


def _char_width(char: str, size: float) -> float:
    if ord(char) < 128:
        if char == " ":
            return size * 0.3
        return size * 0.55
    return size


def _text_width(text: str, size: float) -> float:
    return sum(_char_width(ch, size) for ch in text)


def _wrap_text(text: str, size: float, max_width: float) -> list[str]:
    """按估算宽度折行:ASCII 按词、CJK 按字;显式换行保留。"""
    lines: list[str] = []
    for paragraph in text.split("\n"):
        if not paragraph:
            lines.append("")
            continue
        current = ""
        current_width = 0.0
        for token in _TOKEN_RE.findall(paragraph):
            token_width = _text_width(token, size)
            if current and current_width + token_width > max_width:
                lines.append(current.rstrip())
                current = ""
                current_width = 0.0
                if token.isspace():
                    continue
            if token_width > max_width and not token.isspace():
                # 单个超长 token(长英文串/URL):按字符硬切
                for char in token:
                    char_width = _char_width(char, size)
                    if current and current_width + char_width > max_width:
                        lines.append(current)
                        current = ""
                        current_width = 0.0
                    current += char
                    current_width += char_width
                continue
            current += token
            current_width += token_width
        lines.append(current.rstrip())
    return lines or [""]


def _hex_text(text: str) -> str:
    return text.encode("utf-16-be", "replace").hex().upper()


@dataclass
class _Page:
    commands: list[str] = field(default_factory=list)


class _PdfWriter:
    def __init__(self) -> None:
        self.pages: list[_Page] = []
        self.y = PAGE_HEIGHT - MARGIN
        self._new_page()

    def _new_page(self) -> None:
        self.pages.append(_Page())
        self.y = PAGE_HEIGHT - MARGIN

    @property
    def _commands(self) -> list[str]:
        return self.pages[-1].commands

    def ensure_space(self, height: float) -> None:
        if self.y - height < MARGIN and self.y < PAGE_HEIGHT - MARGIN:
            self._new_page()

    def gap(self, height: float) -> None:
        self.y -= height

    def draw_line(self, text: str, *, size: float, x: float = MARGIN) -> None:
        baseline = self.y - size
        self._commands.append(
            f"BT /F1 {size:.2f} Tf 1 0 0 1 {x:.2f} {baseline:.2f} Tm "
            f"<{_hex_text(text)}> Tj ET"
        )
        self.y -= size * LINE_HEIGHT_FACTOR

    def paragraph(
        self,
        text: str,
        *,
        size: float,
        x: float = MARGIN,
        indent: float = 0.0,
    ) -> None:
        width = max(20.0, CONTENT_WIDTH - (x - MARGIN) - indent)
        for line in _wrap_text(text, size, width):
            self.ensure_space(size * LINE_HEIGHT_FACTOR)
            self.draw_line(line, size=size, x=x + indent)

    def bullets(self, items: list[str], *, size: float) -> None:
        indent = 14.0
        for item in items:
            lines = _wrap_text(item, size, CONTENT_WIDTH - indent)
            for index, line in enumerate(lines):
                self.ensure_space(size * LINE_HEIGHT_FACTOR)
                if index == 0:
                    self.draw_line("-", size=size, x=MARGIN)
                self.draw_line(line, size=size, x=MARGIN + indent)
        self.gap(2.0)

    def table(self, rows: list[list[str]]) -> None:
        columns = len(rows[0])
        col_width = CONTENT_WIDTH / columns
        pad = 4.0
        line_height = TABLE_SIZE * LINE_HEIGHT_FACTOR
        header = rows[0]

        def draw_row(row: list[str], *, header_row: bool = False) -> None:
            wrapped = [
                _wrap_text(cell, TABLE_SIZE, col_width - 2 * pad) for cell in row
            ]
            line_count = max(len(cell_lines) for cell_lines in wrapped)
            row_height = line_count * line_height + 2 * pad
            if self.y - row_height < MARGIN:
                self._new_page()
                if not header_row:
                    draw_row(header, header_row=True)
            top = self.y
            bottom = top - row_height
            self._commands.append(
                f"{MARGIN:.2f} {bottom:.2f} {CONTENT_WIDTH:.2f} {row_height:.2f} re S"
            )
            for col in range(1, columns):
                x = MARGIN + col * col_width
                self._commands.append(f"{x:.2f} {bottom:.2f} m {x:.2f} {top:.2f} l S")
            for col_index, cell_lines in enumerate(wrapped):
                cell_x = MARGIN + col_index * col_width + pad
                text_y = top - pad
                for line in cell_lines:
                    baseline = text_y - TABLE_SIZE
                    self._commands.append(
                        f"BT /F1 {TABLE_SIZE:.2f} Tf 1 0 0 1 {cell_x:.2f} "
                        f"{baseline:.2f} Tm <{_hex_text(line)}> Tj ET"
                    )
                    text_y -= line_height
            self.y = bottom

        for index, row in enumerate(rows):
            draw_row(row, header_row=index == 0)
        self.gap(4.0)

    def build(self) -> bytes:
        # 对象编号:1 Catalog,2 Pages,3 Type0 字体,4 CIDFont,5 FontDescriptor,
        # 之后每页两个对象(Page + 内容流)。
        objects: dict[int, bytes] = {}
        page_ids: list[int] = []
        next_id = 6
        for page in self.pages:
            page_id = next_id
            content_id = next_id + 1
            next_id += 2
            page_ids.append(page_id)
            stream = "\n".join(page.commands).encode("ascii")
            objects[page_id] = (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_WIDTH} "
                f"{PAGE_HEIGHT}] /Resources << /Font << /F1 3 0 R >> >> "
                f"/Contents {content_id} 0 R >>"
            ).encode("ascii")
            objects[content_id] = (
                f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
                + stream
                + b"\nendstream"
            )
        objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
        kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
        objects[2] = (
            f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>"
        ).encode("ascii")
        objects[3] = (
            f"<< /Type /Font /Subtype /Type0 /BaseFont /{FONT_NAME} "
            "/Encoding /UniGB-UCS2-H /DescendantFonts [4 0 R] >>"
        ).encode("ascii")
        objects[4] = (
            f"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /{FONT_NAME} "
            "/CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) "
            "/Supplement 2 >> /FontDescriptor 5 0 R /DW 1000 >>"
        ).encode("ascii")
        objects[5] = (
            f"<< /Type /FontDescriptor /FontName /{FONT_NAME} /Flags 6 "
            "/FontBBox [-25 -254 1000 880] /ItalicAngle 0 /Ascent 880 "
            "/Descent -120 /CapHeight 880 /StemV 93 >>"
        ).encode("ascii")

        total = max(objects)
        output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = [0] * (total + 1)
        for object_id in range(1, total + 1):
            offsets[object_id] = len(output)
            output += f"{object_id} 0 obj\n".encode("ascii")
            output += objects[object_id]
            output += b"\nendobj\n"
        xref_offset = len(output)
        output += f"xref\n0 {total + 1}\n".encode("ascii")
        output += b"0000000000 65535 f \n"
        for object_id in range(1, total + 1):
            output += f"{offsets[object_id]:010d} 00000 n \n".encode("ascii")
        output += (
            f"trailer\n<< /Size {total + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")
        return bytes(output)


def render(arguments: dict[str, Any]) -> bytes:
    writer = _PdfWriter()
    title = arguments.get("title")
    if isinstance(title, str) and title.strip():
        writer.paragraph(title.strip(), size=TITLE_SIZE)
        writer.gap(6.0)
    for block in normalize_blocks(arguments):
        kind = block["type"]
        if kind == "heading":
            writer.gap(4.0)
            size = HEADING_SIZES.get(block["level"], HEADING_SIZES[4])
            writer.paragraph(block["text"], size=size)
            writer.gap(2.0)
        elif kind == "paragraph":
            writer.paragraph(block["text"], size=BODY_SIZE)
            writer.gap(3.0)
        elif kind == "bullets":
            writer.bullets(block["items"], size=BODY_SIZE)
        elif kind == "table":
            writer.table(block["rows"])
    return writer.build()


__all__ = ["render"]
