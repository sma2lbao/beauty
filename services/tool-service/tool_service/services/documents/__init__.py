"""文档生成:docx/xlsx/pptx/pdf 四种格式,产物字节在 tool-service 内生成。

执行路径在 ``execution/document_path.py``:生成字节 → 经 workspace-service
沙箱 ``write_file`` 落进 ``/workspace``。工具 schema 在 ``catalog/doc_tools.py``,
参数校验由 ``common.tools.validate_arguments`` 完成;这里只做语义校验与渲染。

失败统一抛 ``DocumentError``(code 形如 ``tool.invalid_args``),由执行路径转成
工具错误信封回喂模型。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from tool_service.services.documents import docx as docx_render
from tool_service.services.documents import pdf as pdf_render
from tool_service.services.documents import pptx as pptx_render
from tool_service.services.documents import xlsx as xlsx_render
from tool_service.services.documents.spec import DocumentError, normalize_blocks

DOCX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)
XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.presentationml.presentation"
)
PDF_CONTENT_TYPE = "application/pdf"

#: 工具名 → (格式, MIME, kind)
DOCUMENT_TOOLS: dict[str, tuple[str, str, str]] = {
    "docx_create": ("docx", DOCX_CONTENT_TYPE, "document"),
    "xlsx_create": ("xlsx", XLSX_CONTENT_TYPE, "spreadsheet"),
    "pptx_create": ("pptx", PPTX_CONTENT_TYPE, "presentation"),
    "pdf_create": ("pdf", PDF_CONTENT_TYPE, "document"),
}
DOCUMENT_TOOL_NAMES = frozenset(DOCUMENT_TOOLS)

#: 生成字节上限:与交付物回收上限(sandbox_artifacts.MAX_BYTES)和
#: 单 run 默认写预算(max_write_bytes_per_run)保持一致,避免工具成功但成品被丢弃。
MAX_DOCUMENT_BYTES = 5 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class GeneratedDocument:
    """生成结果:字节 + MIME + 种类 + sha256。"""

    data: bytes
    content_type: str
    kind: str
    sha256: str


def build_document(tool_name: str, arguments: dict[str, Any]) -> GeneratedDocument:
    """按工具名生成文档字节;未知工具/渲染失败都抛 DocumentError。"""
    spec = DOCUMENT_TOOLS.get(tool_name)
    if spec is None:
        raise DocumentError("tool.not_found", f"工具 {tool_name} 不是文档生成工具")
    fmt, content_type, kind = spec
    if fmt == "docx":
        data = docx_render.render(arguments)
    elif fmt == "xlsx":
        data = xlsx_render.render(arguments)
    elif fmt == "pptx":
        data = pptx_render.render(arguments)
    else:
        data = pdf_render.render(arguments)
    if len(data) > MAX_DOCUMENT_BYTES:
        raise DocumentError(
            "tool.too_large",
            "生成的文档超过大小上限",
            f"上限 {MAX_DOCUMENT_BYTES} 字节,请减少内容",
        )
    return GeneratedDocument(
        data=data,
        content_type=content_type,
        kind=kind,
        sha256=hashlib.sha256(data).hexdigest(),
    )


__all__ = [
    "DOCUMENT_TOOL_NAMES",
    "DOCUMENT_TOOLS",
    "DOCX_CONTENT_TYPE",
    "DocumentError",
    "GeneratedDocument",
    "MAX_DOCUMENT_BYTES",
    "PDF_CONTENT_TYPE",
    "PPTX_CONTENT_TYPE",
    "XLSX_CONTENT_TYPE",
    "build_document",
    "normalize_blocks",
]
