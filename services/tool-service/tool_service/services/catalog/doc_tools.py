"""文档生成类工具描述符:docx_create / xlsx_create / pptx_create / pdf_create。

产物由 tool-service 进程内生成字节(见 services/documents/),再经沙箱
write_file 写进 /workspace;风险档为 WRITE(走审批策略,chat 模式不装配)。
"""

from __future__ import annotations

from common.tools import ExecutorKind, ToolDescriptor, ToolKind, ToolRisk

_PATH_FIELD = {
    "type": "string",
    "minLength": 1,
    "maxLength": 512,
}

_BLOCK_SCHEMA = {
    "type": "object",
    "properties": {
        "type": {
            "type": "string",
            "enum": ["heading", "paragraph", "bullets", "table"],
        },
        "text": {"type": "string", "maxLength": 20000},
        "level": {"type": "integer", "minimum": 1, "maximum": 4},
        "items": {
            "type": "array",
            "items": {"type": "string", "maxLength": 2000},
            "maxItems": 100,
        },
        "rows": {
            "type": "array",
            "items": {
                "type": "array",
                "items": {
                    "type": ["string", "number", "integer", "boolean", "null"],
                    "maxLength": 2000,
                },
                "maxItems": 20,
            },
            "maxItems": 200,
        },
    },
    "required": ["type"],
    "additionalProperties": False,
}

_BLOCKS_FIELD = {
    "type": "array",
    "items": _BLOCK_SCHEMA,
    "minItems": 1,
    "maxItems": 300,
}

DOCX_CREATE = ToolDescriptor(
    name="docx_create",
    description=(
        "生成 Word 文档(.docx)并写入工作区。blocks 是结构化内容:"
        "heading(text,level 1-4)、paragraph(text)、bullets(items)、"
        "table(rows,首行作表头)。需要交付 Word 报告/方案时使用。"
    ),
    input_schema={
        "type": "object",
        "properties": {
            "path": {**_PATH_FIELD, "pattern": r"(?i)\.docx$"},
            "title": {"type": "string", "maxLength": 200},
            "blocks": _BLOCKS_FIELD,
        },
        "required": ["path", "blocks"],
        "additionalProperties": False,
    },
    risk=ToolRisk.WRITE,
    kind=ToolKind.FUNCTION,
    executor=ExecutorKind.SANDBOX,
    timeout_seconds=60.0,
)

XLSX_CREATE = ToolDescriptor(
    name="xlsx_create",
    description=(
        "生成 Excel 工作簿(.xlsx)并写入工作区。sheets 每项含 name 与 rows"
        "(二维数组,首行通常作表头)。需要交付表格/数据清单时使用。"
    ),
    input_schema={
        "type": "object",
        "properties": {
            "path": {**_PATH_FIELD, "pattern": r"(?i)\.xlsx$"},
            "sheets": {
                "type": "array",
                "minItems": 1,
                "maxItems": 20,
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "maxLength": 60},
                        "rows": {
                            "type": "array",
                            "maxItems": 500,
                            "items": {
                                "type": "array",
                                "maxItems": 50,
                                "items": {
                                    "type": [
                                        "string",
                                        "number",
                                        "integer",
                                        "boolean",
                                        "null",
                                    ],
                                    "maxLength": 2000,
                                },
                            },
                        },
                    },
                    "required": ["name", "rows"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["path", "sheets"],
        "additionalProperties": False,
    },
    risk=ToolRisk.WRITE,
    kind=ToolKind.FUNCTION,
    executor=ExecutorKind.SANDBOX,
    timeout_seconds=60.0,
)

PPTX_CREATE = ToolDescriptor(
    name="pptx_create",
    description=(
        "生成 PowerPoint 演示文稿(.pptx)并写入工作区。可选 title/subtitle 作封面,"
        "slides 每项含 title 与 bullets(要点字符串数组)。需要交付幻灯片时使用。"
    ),
    input_schema={
        "type": "object",
        "properties": {
            "path": {**_PATH_FIELD, "pattern": r"(?i)\.pptx$"},
            "title": {"type": "string", "maxLength": 200},
            "subtitle": {"type": "string", "maxLength": 300},
            "slides": {
                "type": "array",
                "minItems": 1,
                "maxItems": 100,
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "maxLength": 200},
                        "bullets": {
                            "type": "array",
                            "items": {"type": "string", "maxLength": 2000},
                            "maxItems": 50,
                        },
                    },
                    "required": ["title"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["path", "slides"],
        "additionalProperties": False,
    },
    risk=ToolRisk.WRITE,
    kind=ToolKind.FUNCTION,
    executor=ExecutorKind.SANDBOX,
    timeout_seconds=90.0,
)

PDF_CREATE = ToolDescriptor(
    name="pdf_create",
    description=(
        "生成 PDF 文档(.pdf)并写入工作区,支持中文。blocks 与 docx_create 相同:"
        "heading(text,level 1-4)、paragraph(text)、bullets(items)、table(rows)。"
    ),
    input_schema={
        "type": "object",
        "properties": {
            "path": {**_PATH_FIELD, "pattern": r"(?i)\.pdf$"},
            "title": {"type": "string", "maxLength": 200},
            "blocks": _BLOCKS_FIELD,
        },
        "required": ["path", "blocks"],
        "additionalProperties": False,
    },
    risk=ToolRisk.WRITE,
    kind=ToolKind.FUNCTION,
    executor=ExecutorKind.SANDBOX,
    timeout_seconds=90.0,
)
