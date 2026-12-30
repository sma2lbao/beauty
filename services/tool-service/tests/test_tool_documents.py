"""文档生成工具:docx/xlsx/pptx/pdf 生成、落盘、参数与路径校验、开关。"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Any

from common.tools import ExecutorKind, ToolRisk
from openpyxl import load_workbook
from pypdf import PdfReader
from tool_service.services import catalog

from tests.conftest import ACCOUNT, FakeSandboxProvider, _settings
from tests.execution_support import execution_context, make_runner

BLOCKS = [
    {"type": "heading", "text": "季度报告", "level": 1},
    {"type": "paragraph", "text": "本季度收入增长。"},
    {"type": "bullets", "items": ["收入 42", "留存提升"]},
    {
        "type": "table",
        "rows": [["指标", "数值"], ["收入", 42], ["用户", 1200]],
    },
]


def test_document_descriptors_shape() -> None:
    for name, executor in (
        ("docx_create", ExecutorKind.SANDBOX),
        ("xlsx_create", ExecutorKind.SANDBOX),
        ("pptx_create", ExecutorKind.SANDBOX),
        ("pdf_create", ExecutorKind.SANDBOX),
    ):
        descriptor = catalog.find_descriptor(name)
        assert descriptor is not None
        assert descriptor.risk is ToolRisk.WRITE
        assert descriptor.executor is executor
        assert descriptor.input_schema["additionalProperties"] is False
        assert descriptor.input_schema["required"][0] == "path"


async def test_docx_create_writes_document(tmp_path: Path) -> None:
    provider = FakeSandboxProvider()
    runner = make_runner(tmp_path, provider)

    outcome = await runner.execute(
        execution_context(approved=True),
        "docx_create",
        {"path": "reports/季度报告.docx", "title": "季度报告", "blocks": BLOCKS},
    )

    assert outcome.response.ok is True
    result = outcome.response.result or {}
    assert result["path"] == "reports/季度报告.docx"
    assert result["content_type"] == (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    assert result["kind"] == "document"
    assert result["bytes"] == len(provider.written_files[0]["data"])
    written = provider.written_files[0]
    assert written["path"] == "/workspace/reports/季度报告.docx"
    with zipfile.ZipFile(io.BytesIO(written["data"])) as archive:
        document = archive.read("word/document.xml").decode("utf-8")
    assert "季度报告" in document
    assert "本季度收入增长" in document
    assert "收入 42" in document


async def test_xlsx_create_writes_workbook(tmp_path: Path) -> None:
    provider = FakeSandboxProvider()
    runner = make_runner(tmp_path, provider)

    outcome = await runner.execute(
        execution_context(approved=True),
        "xlsx_create",
        {
            "path": "销售.xlsx",
            "sheets": [
                {
                    "name": "销售/明细",
                    "rows": [["产品", "销量"], ["键盘", 12], ["鼠标", True]],
                }
            ],
        },
    )

    assert outcome.response.ok is True
    data = provider.written_files[0]["data"]
    workbook = load_workbook(io.BytesIO(data))
    sheet = workbook["销售_明细"]
    assert sheet["A1"].value == "产品"
    assert sheet["B2"].value == 12
    assert sheet["B3"].value is True
    assert outcome.response.result["kind"] == "spreadsheet"


async def test_pptx_create_writes_presentation(tmp_path: Path) -> None:
    provider = FakeSandboxProvider()
    runner = make_runner(tmp_path, provider)

    outcome = await runner.execute(
        execution_context(approved=True),
        "pptx_create",
        {
            "path": "复盘.pptx",
            "title": "年度复盘",
            "subtitle": "2026",
            "slides": [
                {"title": "增长", "bullets": ["收入 +30%", "留存提升"]},
                {"title": "下一步", "bullets": ["扩展渠道"]},
            ],
        },
    )

    assert outcome.response.ok is True
    data = provider.written_files[0]["data"]
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = set(archive.namelist())
        assert "ppt/presentation.xml" in names
        assert "ppt/slides/slide1.xml" in names
        assert "ppt/slides/slide3.xml" in names
        assert "ppt/slides/slide4.xml" not in names
        presentation = archive.read("ppt/presentation.xml").decode("utf-8")
        assert presentation.count("<p:sldId ") == 3  # 封面 + 两页
        texts = "".join(
            archive.read(f"ppt/slides/slide{index}.xml").decode("utf-8")
            for index in (1, 2, 3)
        )
    assert "年度复盘" in texts
    assert "收入 +30%" in texts
    assert "扩展渠道" in texts
    assert outcome.response.result["kind"] == "presentation"


async def test_pdf_create_writes_pdf(tmp_path: Path) -> None:
    provider = FakeSandboxProvider()
    runner = make_runner(tmp_path, provider)

    outcome = await runner.execute(
        execution_context(approved=True),
        "pdf_create",
        {"path": "报告.pdf", "title": "季度报告", "blocks": BLOCKS},
    )

    assert outcome.response.ok is True
    data = provider.written_files[0]["data"]
    assert data.startswith(b"%PDF")
    reader = PdfReader(io.BytesIO(data))
    assert len(reader.pages) >= 1
    assert outcome.response.result["content_type"] == "application/pdf"


async def test_document_rejects_path_escape_and_bad_suffix(tmp_path: Path) -> None:
    provider = FakeSandboxProvider()
    runner = make_runner(tmp_path, provider)

    escape = await runner.execute(
        execution_context(approved=True),
        "docx_create",
        {"path": "../escape.docx", "blocks": BLOCKS},
    )
    assert escape.response.ok is False
    assert escape.response.error.code == "tool.invalid_path"

    outside = await runner.execute(
        execution_context(approved=True),
        "docx_create",
        {"path": "/etc/escape.docx", "blocks": BLOCKS},
    )
    assert outside.response.ok is False
    assert outside.response.error.code == "tool.invalid_path"

    bad_suffix = await runner.execute(
        execution_context(approved=True),
        "docx_create",
        {"path": "report.pdf", "blocks": BLOCKS},
    )
    assert bad_suffix.response.ok is False
    assert bad_suffix.response.error.code == "tool.invalid_args"
    assert provider.written_files == []


async def test_document_rejects_empty_blocks(tmp_path: Path) -> None:
    provider = FakeSandboxProvider()
    runner = make_runner(tmp_path, provider)

    outcome = await runner.execute(
        execution_context(approved=True),
        "pdf_create",
        {"path": "empty.pdf", "blocks": []},
    )
    assert outcome.response.ok is False
    assert outcome.response.error.code == "tool.invalid_args"


async def test_document_write_failure_maps_to_tool_error(tmp_path: Path) -> None:
    from common.errors import UpstreamError

    provider = FakeSandboxProvider()
    provider.write_error = UpstreamError("sandbox.unreachable", "沙箱不可达")
    runner = make_runner(tmp_path, provider)

    outcome = await runner.execute(
        execution_context(approved=True),
        "docx_create",
        {"path": "a.docx", "blocks": BLOCKS},
    )
    assert outcome.response.ok is False
    assert outcome.response.error.code == "tool.upstream_error"


async def test_document_tools_require_approval(tmp_path: Path) -> None:
    from common.errors import PermissionDeniedError

    provider = FakeSandboxProvider()
    runner = make_runner(tmp_path, provider)

    try:
        await runner.execute(
            execution_context(),
            "docx_create",
            {"path": "a.docx", "blocks": BLOCKS},
        )
    except PermissionDeniedError as exc:
        assert exc.code == "tool.confirmation_required"
    else:  # pragma: no cover - 未审批必须被拒绝
        raise AssertionError("WRITE 工具未审批时应拒绝执行")
    assert provider.written_files == []


def test_docx_create_works_through_execute_api_with_run_and_conversation(
    client, sandbox_provider: FakeSandboxProvider
) -> None:
    """真实 API 链路(带 run_id / conversation_id)不能被读前置门禁拦下。"""

    for call_id, extra in (
        ("call-doc-run", {"run_id": "run-doc-1"}),
        ("call-doc-conv", {"conversation_id": "conv-doc-1"}),
    ):
        response = client.post(
            "/v1/tools/docx_create:execute",
            json={
                "tool_call_id": call_id,
                "arguments": {
                    "path": f"{call_id}.docx",
                    "title": "季度报告",
                    "blocks": BLOCKS,
                },
                "approved": True,
                **extra,
            },
            headers=ACCOUNT,
        )
        body = response.json()
        assert response.status_code == 200
        assert body["ok"] is True, body
        assert body["kind"] == "document"
    assert len(sandbox_provider.written_files) == 2


def test_documents_switch_hides_tools(tmp_path: Path) -> None:
    from tool_service.services.execution import is_available

    settings: Any = _settings(tmp_path, documents_enabled=False)
    assert is_available("docx_create", settings) is False
    assert is_available("xlsx_create", settings) is False
    assert is_available("pptx_create", settings) is False
    assert is_available("pdf_create", settings) is False
    enabled = _settings(tmp_path, documents_enabled=True)
    assert is_available("docx_create", enabled) is True
