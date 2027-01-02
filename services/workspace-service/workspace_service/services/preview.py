"""交付物服务端预览:PDF 原样返回,Office(docx/xlsx/pptx)解析为安全 HTML。

只依赖标准库(zipfile + ElementTree),不依赖沙箱或 LibreOffice:预览是纯函数,
在沙箱回收、离线、多副本环境下行为一致。输出 HTML 不含脚本,文本全部转义,
前端用 `sandbox` iframe 渲染。

错误语义:
- 不支持的类型 → 415 ``artifact.preview_unsupported``;
- 文件损坏/缺少必需部件 → 422 ``artifact.preview_failed``;
- 解压后超过上限 → 413 ``artifact.preview_too_large``。
"""

from __future__ import annotations

import html
import io
import posixpath
import zipfile
from dataclasses import dataclass
from xml.etree import ElementTree as ET

from common.errors import AppError

PDF_CONTENT_TYPE = "application/pdf"
DOCX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)
XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.presentationml.presentation"
)
OFFICE_TYPES = {DOCX_CONTENT_TYPE, XLSX_CONTENT_TYPE, PPTX_CONTENT_TYPE}

#: 单个 zip 部件解压后的上限(防 zip 炸弹)
MAX_MEMBER_BYTES = 20 * 1024 * 1024
#: 整个 Office 包解压后的总上限,防止多部件叠加撑爆内存
MAX_TOTAL_BYTES = 100 * 1024 * 1024
#: 预览输出里单个表格/幻灯片的行数/页数上限
MAX_PREVIEW_ROWS = 200
MAX_PREVIEW_COLUMNS = 30
MAX_PREVIEW_SLIDES = 100

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PKG_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"


class PreviewUnsupportedError(AppError):
    status = 415


class PreviewFailedError(AppError):
    status = 422


class PreviewTooLargeError(AppError):
    status = 413


@dataclass(frozen=True, slots=True)
class Preview:
    """预览结果:媒体类型 + 原始字节(HTML 为 UTF-8 编码)。"""

    media_type: str
    body: bytes


def base_content_type(content_type: str | None) -> str:
    return str(content_type or "").split(";", 1)[0].strip().lower()


def _suffix(filename: str | None) -> str:
    name = str(filename or "")
    dot = name.rfind(".")
    return name[dot:].lower() if dot >= 0 else ""


def preview_kind(record_content_type: str | None, filename: str | None) -> str:
    """按 MIME 优先、扩展名兜底识别预览类型:pdf/docx/xlsx/pptx 或空串。"""
    base = base_content_type(record_content_type)
    if base == PDF_CONTENT_TYPE:
        return "pdf"
    if base in OFFICE_TYPES:
        return {
            DOCX_CONTENT_TYPE: "docx",
            XLSX_CONTENT_TYPE: "xlsx",
            PPTX_CONTENT_TYPE: "pptx",
        }[base]
    return {".pdf": "pdf", ".docx": "docx", ".xlsx": "xlsx", ".pptx": "pptx"}.get(
        _suffix(filename), ""
    )


def render_preview(
    data: bytes, content_type: str | None, filename: str | None
) -> Preview:
    """把交付物字节渲染成可预览内容;PDF 原样返回,Office 转 HTML。"""
    kind = preview_kind(content_type, filename)
    if kind == "pdf":
        return Preview(media_type=PDF_CONTENT_TYPE, body=data)
    if not kind:
        raise PreviewUnsupportedError(
            "artifact.preview_unsupported",
            "该文件类型不支持服务端预览",
            details={"content_type": base_content_type(content_type) or None},
        )
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            total_bytes = sum(max(info.file_size, 0) for info in archive.infolist())
            if total_bytes > MAX_TOTAL_BYTES:
                raise PreviewTooLargeError(
                    "artifact.preview_too_large",
                    "交付物预览内容超过上限",
                    details={"limit_bytes": MAX_TOTAL_BYTES},
                )
            if kind == "docx":
                page = _render_docx(archive)
            elif kind == "xlsx":
                page = _render_xlsx(archive)
            else:
                page = _render_pptx(archive)
    except PreviewTooLargeError:
        raise
    except PreviewFailedError:
        raise
    except (
        zipfile.BadZipFile,
        ET.ParseError,
        KeyError,
        ValueError,
        RuntimeError,
        NotImplementedError,
    ) as exc:
        raise PreviewFailedError(
            "artifact.preview_failed",
            "交付物解析失败,无法生成预览",
            details={"reason": type(exc).__name__},
        ) from exc
    return Preview(media_type="text/html; charset=utf-8", body=page.encode("utf-8"))


# ---- zip 与 XML 公共辅助 -------------------------------------------------


def _read_member(archive: zipfile.ZipFile, name: str) -> bytes:
    try:
        info = archive.getinfo(name)
    except KeyError as exc:
        raise PreviewFailedError(
            "artifact.preview_failed",
            "交付物缺少必需部件,无法生成预览",
            details={"part": name},
        ) from exc
    if info.file_size > MAX_MEMBER_BYTES:
        raise PreviewTooLargeError(
            "artifact.preview_too_large",
            "交付物预览内容超过上限",
            details={"part": name, "limit_bytes": MAX_MEMBER_BYTES},
        )
    return archive.read(info)


def _read_xml(archive: zipfile.ZipFile, name: str) -> ET.Element:
    try:
        return ET.fromstring(_read_member(archive, name))
    except ET.ParseError as exc:
        raise PreviewFailedError(
            "artifact.preview_failed",
            "交付物 XML 部件损坏",
            details={"part": name},
        ) from exc


def _relationships(archive: zipfile.ZipFile, part: str) -> dict[str, str]:
    """读某个部件的关系表:rId → 归一化后的包内绝对路径(不带前导 /)。"""
    base = posixpath.dirname(part)
    rels_path = posixpath.join(base, "_rels", posixpath.basename(part) + ".rels")
    try:
        root = _read_xml(archive, rels_path)
    except PreviewFailedError:
        return {}
    mapping: dict[str, str] = {}
    for rel in root.findall(f"{PKG_REL}Relationship"):
        rid = rel.get("Id")
        target = rel.get("Target")
        if not rid or not target:
            continue
        if target.startswith("/"):
            resolved = target.lstrip("/")
        else:
            resolved = posixpath.normpath(posixpath.join(base, target))
        mapping[rid] = resolved
    return mapping


def _text_of(element: ET.Element, tag: str) -> str:
    return "".join(node.text or "" for node in element.iter(tag))


def _page(title: str, body: str) -> str:
    """统一预览外壳:纯展示 CSS,无脚本、无外部资源。"""
    safe_title = html.escape(title, quote=True)
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        f"<title>{safe_title}</title><style>"
        "body{margin:0;padding:24px 32px;background:#f6f7f9;color:#1f2328;"
        "font:14px/1.7 -apple-system,BlinkMacSystemFont,'Segoe UI',"
        "'PingFang SC','Microsoft YaHei',sans-serif}"
        ".page{max-width:960px;margin:0 auto;background:#fff;border:1px solid #d8dee4;"
        "border-radius:8px;padding:32px 40px;box-sizing:border-box}"
        "h1,h2,h3,h4{margin:1.1em 0 .5em;line-height:1.35}"
        "h1{font-size:24px}h2{font-size:20px}h3{font-size:17px}h4{font-size:15px}"
        "p{margin:.5em 0;white-space:pre-wrap}"
        "ul{margin:.5em 0;padding-left:1.4em}"
        "table{border-collapse:collapse;width:100%;margin:12px 0;font-size:13px}"
        "th,td{border:1px solid #d0d7de;padding:6px 10px;text-align:left;"
        "vertical-align:top;white-space:pre-wrap}"
        "th{background:#f3f5f7;font-weight:600}"
        ".meta{color:#6e7781;font-size:12px;margin:0 0 16px}"
        ".sheet-title,.slide-title{font-size:17px;font-weight:600;margin:20px 0 8px}"
        ".slide{border:1px solid #d8dee4;border-radius:8px;padding:20px 24px;"
        "margin:16px 0;background:#fff}"
        ".note{color:#6e7781;font-size:12px;margin-top:8px}"
        '</style></head><body><div class="page">'
        f"{body}</div></body></html>"
    )


# ---- docx ---------------------------------------------------------------


def _docx_paragraph_text(paragraph: ET.Element) -> str:
    return "".join(node.text or "" for node in paragraph.iter(f"{W}t"))


def _docx_heading_level(paragraph: ET.Element) -> int:
    style = paragraph.find(f"{W}pPr/{W}pStyle")
    if style is None:
        return 0
    value = str(style.get(f"{W}val") or "")
    lowered = value.lower()
    if lowered == "title":
        return 1
    if lowered.startswith("heading"):
        digits = "".join(ch for ch in lowered if ch.isdigit())
        if digits:
            return max(1, min(4, int(digits)))
        return 1
    return 0


def _docx_table(table: ET.Element) -> str:
    rows: list[str] = []
    for row_index, row in enumerate(table.findall(f"{W}tr")):
        cells: list[str] = []
        tag = "th" if row_index == 0 else "td"
        for cell in row.findall(f"{W}tc"):
            text = "\n".join(
                _docx_paragraph_text(p) for p in cell.findall(f"{W}p")
            ).strip()
            cells.append(f"<{tag}>{html.escape(text)}</{tag}>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return "<table>" + "".join(rows) + "</table>"


def _render_docx(archive: zipfile.ZipFile) -> str:
    root = _read_xml(archive, "word/document.xml")
    body = root.find(f"{W}body")
    if body is None:
        raise PreviewFailedError("artifact.preview_failed", "Word 文档缺少正文部件")
    parts: list[str] = []
    for child in body:
        if child.tag == f"{W}p":
            text = _docx_paragraph_text(child).strip()
            if not text:
                continue
            level = _docx_heading_level(child)
            if level:
                parts.append(f"<h{level}>{html.escape(text)}</h{level}>")
            else:
                parts.append(f"<p>{html.escape(text)}</p>")
        elif child.tag == f"{W}tbl":
            parts.append(_docx_table(child))
    return _page("文档预览", "".join(parts) or '<p class="meta">文档为空。</p>')


# ---- xlsx ---------------------------------------------------------------


def _shared_strings(archive: zipfile.ZipFile) -> list[str]:
    try:
        root = _read_xml(archive, "xl/sharedStrings.xml")
    except PreviewFailedError:
        return []
    return [
        "".join(node.text or "" for node in item.iter(f"{S}t"))
        for item in root.findall(f"{S}si")
    ]


def _column_index(ref: str) -> int:
    index = 0
    for ch in ref:
        if ch.isalpha():
            index = index * 26 + (ord(ch.upper()) - ord("A") + 1)
        else:
            break
    return max(0, index - 1)


def _xlsx_cell_value(cell: ET.Element, shared: list[str]) -> str:
    cell_type = str(cell.get("t") or "")
    if cell_type == "inlineStr":
        return _text_of(cell.find(f"{S}is") or ET.Element("x"), f"{S}t")
    value_node = cell.find(f"{S}v")
    raw = (value_node.text or "") if value_node is not None else ""
    if cell_type == "s":
        try:
            return shared[int(raw)]
        except (ValueError, IndexError):
            return ""
    if cell_type == "b":
        return "TRUE" if raw == "1" else "FALSE"
    return raw


def _xlsx_sheet_html(
    archive: zipfile.ZipFile, part: str, shared: list[str]
) -> tuple[str, bool]:
    root = _read_xml(archive, part)
    sheet_data = root.find(f"{S}sheetData")
    if sheet_data is None:
        return '<p class="meta">空工作表。</p>', False
    rows_html: list[str] = []
    truncated = False
    for row_index, row in enumerate(sheet_data.findall(f"{S}row")):
        if row_index >= MAX_PREVIEW_ROWS:
            truncated = True
            break
        cells: dict[int, str] = {}
        next_index = 0
        for cell in row.findall(f"{S}c"):
            ref = str(cell.get("r") or "")
            col = _column_index(ref) if ref else next_index
            next_index = col + 1
            if col >= MAX_PREVIEW_COLUMNS:
                truncated = True
                continue
            cells[col] = _xlsx_cell_value(cell, shared)
        if not cells:
            continue
        width = max(cells) + 1
        tag = "th" if row_index == 0 else "td"
        row_html = "".join(
            f"<{tag}>{html.escape(cells.get(index, ''))}</{tag}>"
            for index in range(width)
        )
        rows_html.append(f"<tr>{row_html}</tr>")
    if not rows_html:
        return '<p class="meta">空工作表。</p>', truncated
    return "<table>" + "".join(rows_html) + "</table>", truncated


def _render_xlsx(archive: zipfile.ZipFile) -> str:
    workbook = _read_xml(archive, "xl/workbook.xml")
    rels = _relationships(archive, "xl/workbook.xml")
    shared = _shared_strings(archive)
    sections: list[str] = []
    any_truncated = False
    sheets = workbook.findall(f"{S}sheets/{S}sheet")
    if not sheets:
        raise PreviewFailedError("artifact.preview_failed", "工作簿没有工作表")
    for sheet in sheets:
        name = str(sheet.get("name") or "Sheet")
        rid = sheet.get(f"{R}id")
        part = rels.get(str(rid)) if rid else None
        if not part:
            continue
        table_html, truncated = _xlsx_sheet_html(archive, part, shared)
        any_truncated = any_truncated or truncated
        sections.append(f'<h3 class="sheet-title">{html.escape(name)}</h3>{table_html}')
    if any_truncated:
        sections.append(
            '<p class="note">仅展示前 '
            f"{MAX_PREVIEW_ROWS} 行 / {MAX_PREVIEW_COLUMNS} 列,完整内容请下载查看。</p>"
        )
    return _page("表格预览", "".join(sections))


# ---- pptx ---------------------------------------------------------------


def _pptx_slide_shapes(root: ET.Element) -> list[list[str]]:
    """按形状收集文本段落:每个形状一个字符串列表(第一段作标题,其余作要点)。"""
    shapes: list[list[str]] = []
    for shape in root.iter(f"{P}sp"):
        text_body = shape.find(f"{P}txBody")
        if text_body is None:
            continue
        paragraphs = []
        for paragraph in text_body.findall(f"{A}p"):
            text = "".join(node.text or "" for node in paragraph.iter(f"{A}t")).strip()
            if text:
                paragraphs.append(text)
        if paragraphs:
            shapes.append(paragraphs)
    return shapes


def _render_pptx(archive: zipfile.ZipFile) -> str:
    presentation = _read_xml(archive, "ppt/presentation.xml")
    rels = _relationships(archive, "ppt/presentation.xml")
    slide_ids = presentation.findall(f"{P}sldIdLst/{P}sldId")
    if not slide_ids:
        raise PreviewFailedError("artifact.preview_failed", "演示文稿没有幻灯片")
    sections: list[str] = []
    for index, slide_id in enumerate(slide_ids):
        if index >= MAX_PREVIEW_SLIDES:
            sections.append(
                '<p class="note">仅展示前 '
                f"{MAX_PREVIEW_SLIDES} 页,完整内容请下载查看。</p>"
            )
            break
        rid = slide_id.get(f"{R}id")
        part = rels.get(str(rid)) if rid else None
        if not part:
            continue
        root = _read_xml(archive, part)
        shapes = _pptx_slide_shapes(root)
        if not shapes:
            sections.append(
                '<section class="slide"><p class="meta">'
                f"第 {index + 1} 页(无文本)</p></section>"
            )
            continue
        title = shapes[0][0]
        bullets = [line for shape in shapes for line in shape]
        # 第一段已作标题,去掉重复的标题文本
        if bullets and bullets[0] == title:
            bullets = bullets[1:]
        list_html = (
            "<ul>"
            + "".join(f"<li>{html.escape(item)}</li>" for item in bullets)
            + "</ul>"
            if bullets
            else ""
        )
        sections.append(
            '<section class="slide">'
            f'<p class="meta">第 {index + 1} 页</p>'
            f"<h2>{html.escape(title)}</h2>{list_html}</section>"
        )
    return _page("幻灯片预览", "".join(sections))
