"""产物预览与打包:Office 解析为无脚本 HTML、PDF 原样、多产物 zip 与来源字段。"""

from __future__ import annotations

import base64
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient
from workspace_service.main import create_app
from workspace_service.services import preview as preview_module

from tests.conftest import ACCOUNT, OTHER, _create_artifact, _settings, verifier

DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.presentation"

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
S_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def _zip(parts: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in parts.items():
            archive.writestr(name, text)
    return buffer.getvalue()


def _docx_bytes() -> bytes:
    return _zip(
        {
            "word/document.xml": (
                f'<w:document xmlns:w="{W_NS}"><w:body>'
                '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
                "<w:r><w:t>季度报告</w:t></w:r></w:p>"
                "<w:p><w:r><w:t>第一段正文</w:t></w:r></w:p>"
                "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>指标</w:t></w:r></w:p></w:tc>"
                "<w:tc><w:p><w:r><w:t>数值</w:t></w:r></w:p></w:tc></w:tr>"
                "<w:tr><w:tc><w:p><w:r><w:t>收入</w:t></w:r></w:p></w:tc>"
                "<w:tc><w:p><w:r><w:t>42</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
                "</w:body></w:document>"
            )
        }
    )


def _xlsx_bytes() -> bytes:
    return _zip(
        {
            "xl/workbook.xml": (
                f'<workbook xmlns="{S_NS}" xmlns:r="{R_NS}"><sheets>'
                '<sheet name="销售" sheetId="1" r:id="rId1"/></sheets></workbook>'
            ),
            "xl/_rels/workbook.xml.rels": (
                f'<Relationships xmlns="{PKG_REL_NS}">'
                '<Relationship Id="rId1" Type="worksheet" '
                'Target="worksheets/sheet1.xml"/>'
                "</Relationships>"
            ),
            "xl/sharedStrings.xml": (
                f'<sst xmlns="{S_NS}">'
                "<si><t>产品</t></si><si><t>销量</t></si><si><t>键盘</t></si>"
                "</sst>"
            ),
            "xl/worksheets/sheet1.xml": (
                f'<worksheet xmlns="{S_NS}"><sheetData>'
                '<row r="1"><c r="A1" t="s"><v>0</v></c>'
                '<c r="B1" t="s"><v>1</v></c></row>'
                '<row r="2"><c r="A2" t="s"><v>2</v></c>'
                '<c r="B2"><v>12</v></c></row>'
                "</sheetData></worksheet>"
            ),
        }
    )


def _pptx_bytes() -> bytes:
    return _zip(
        {
            "ppt/presentation.xml": (
                f'<p:presentation xmlns:p="{P_NS}" xmlns:r="{R_NS}">'
                '<p:sldIdLst><p:sldId id="256" r:id="rId2"/></p:sldIdLst>'
                "</p:presentation>"
            ),
            "ppt/_rels/presentation.xml.rels": (
                f'<Relationships xmlns="{PKG_REL_NS}">'
                '<Relationship Id="rId2" Type="slide" Target="slides/slide1.xml"/>'
                "</Relationships>"
            ),
            "ppt/slides/slide1.xml": (
                f'<p:sld xmlns:p="{P_NS}" xmlns:a="{A_NS}"><p:cSld><p:spTree>'
                "<p:sp><p:txBody><a:p><a:r><a:t>年度复盘</a:t></a:r></a:p></p:txBody></p:sp>"
                "<p:sp><p:txBody><a:p><a:r><a:t>增长 30%</a:t></a:r></a:p>"
                "<a:p><a:r><a:t>留存提升</a:t></a:r></a:p></p:txBody></p:sp>"
                "</p:spTree></p:cSld></p:sld>"
            ),
        }
    )


def _create_binary(
    client: TestClient,
    data: bytes,
    *,
    title: str = "文档",
    filename: str | None = None,
    content_type: str | None = None,
    **extra,
):
    payload = {
        "title": title,
        "content_base64": base64.b64encode(data).decode("ascii"),
        **extra,
    }
    if filename is not None:
        payload["filename"] = filename
    if content_type is not None:
        payload["content_type"] = content_type
    return client.post("/v1/artifacts", json=payload, headers=ACCOUNT)


# ---- 来源字段 -----------------------------------------------------------


def test_artifact_source_roundtrip(client: TestClient) -> None:
    created = _create_artifact(client, source="sandbox", run_id="run-9").json()
    assert created["source"] == "sandbox"
    listed = client.get(
        f"/v1/workspaces/{created['workspace_id']}/artifacts", headers=ACCOUNT
    ).json()
    assert listed[0]["source"] == "sandbox"
    assert listed[0]["content_type"] == "text/markdown"


# ---- 预览 ---------------------------------------------------------------


def test_docx_preview_renders_html(client: TestClient) -> None:
    created = _create_binary(
        client, _docx_bytes(), filename="季度报告.docx", content_type=DOCX_TYPE
    ).json()
    response = client.get(f"/v1/artifacts/{created['id']}/preview", headers=ACCOUNT)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "inline" in response.headers["content-disposition"]
    assert "sandbox" in response.headers["content-security-policy"]
    text = response.text
    assert "<h1>季度报告</h1>" in text
    assert "<p>第一段正文</p>" in text
    assert "<th>指标</th>" in text
    assert "<td>收入</td>" in text
    assert "<script" not in text


def test_xlsx_preview_renders_tables(client: TestClient) -> None:
    created = _create_binary(
        client, _xlsx_bytes(), filename="销售.xlsx", content_type=XLSX_TYPE
    ).json()
    response = client.get(f"/v1/artifacts/{created['id']}/preview", headers=ACCOUNT)
    assert response.status_code == 200
    text = response.text
    assert "销售" in text
    assert "<th>产品</th>" in text
    assert "<td>键盘</td>" in text
    assert "<td>12</td>" in text


def test_pptx_preview_renders_slides(client: TestClient) -> None:
    created = _create_binary(
        client, _pptx_bytes(), filename="复盘.pptx", content_type=PPTX_TYPE
    ).json()
    response = client.get(f"/v1/artifacts/{created['id']}/preview", headers=ACCOUNT)
    assert response.status_code == 200
    text = response.text
    assert "年度复盘" in text
    assert "<li>增长 30%</li>" in text
    assert "<li>留存提升</li>" in text


def test_pdf_preview_returns_original_bytes(client: TestClient) -> None:
    pdf = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
    created = _create_binary(
        client, pdf, filename="报告.pdf", content_type="application/pdf"
    ).json()
    response = client.get(f"/v1/artifacts/{created['id']}/preview", headers=ACCOUNT)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.content == pdf


def test_preview_unsupported_type_is_415(client: TestClient) -> None:
    created = _create_artifact(client, filename="a.md").json()
    response = client.get(f"/v1/artifacts/{created['id']}/preview", headers=ACCOUNT)
    assert response.status_code == 415
    assert response.json()["code"] == "artifact.preview_unsupported"


def test_preview_corrupt_office_is_422(client: TestClient) -> None:
    created = _create_binary(
        client, b"not-a-zip", filename="坏.docx", content_type=DOCX_TYPE
    ).json()
    response = client.get(f"/v1/artifacts/{created['id']}/preview", headers=ACCOUNT)
    assert response.status_code == 422
    assert response.json()["code"] == "artifact.preview_failed"


def test_preview_rejects_zip_bomb_total_size(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = _create_binary(
        client, _docx_bytes(), filename="大报告.docx", content_type=DOCX_TYPE
    ).json()
    monkeypatch.setattr(preview_module, "MAX_TOTAL_BYTES", 4)
    response = client.get(f"/v1/artifacts/{created['id']}/preview", headers=ACCOUNT)
    assert response.status_code == 413
    assert response.json()["code"] == "artifact.preview_too_large"


def test_preview_is_account_isolated(client: TestClient) -> None:
    created = _create_binary(
        client, _docx_bytes(), filename="报告.docx", content_type=DOCX_TYPE
    ).json()
    response = client.get(f"/v1/artifacts/{created['id']}/preview", headers=OTHER)
    assert response.status_code == 404


# ---- 打包 ---------------------------------------------------------------


def test_package_artifacts_returns_zip_with_manifest(client: TestClient) -> None:
    first = _create_artifact(client, title="周报", content="# 周报\n").json()
    second = _create_binary(
        client,
        b"\x89PNG\r\n\x1a\npayload",
        title="截图",
        filename="shot.png",
        content_type="image/png",
        source="sandbox",
    ).json()

    response = client.post(
        "/v1/artifacts:package",
        json={"ids": [first["id"], second["id"], first["id"]]},
        headers=ACCOUNT,
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = archive.namelist()
        assert names == ["周报.md", "shot.png", "manifest.json"]
        assert archive.read("shot.png") == b"\x89PNG\r\n\x1a\npayload"
        manifest = json.loads(archive.read("manifest.json"))
    assert [item["id"] for item in manifest["artifacts"]] == [
        first["id"],
        second["id"],
    ]
    assert manifest["artifacts"][1]["source"] == "sandbox"
    assert manifest["artifacts"][1]["content_type"] == "image/png"


def test_package_dedupes_duplicate_filenames(client: TestClient) -> None:
    first = _create_artifact(client, title="报告", content="a").json()
    second = _create_artifact(client, title="报告", content="b").json()
    response = client.post(
        "/v1/artifacts:package",
        json={"ids": [first["id"], second["id"]]},
        headers=ACCOUNT,
    )
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = archive.namelist()
    assert "报告.md" in names
    assert any(name.startswith("报告 (2)") for name in names)


def test_package_rejects_other_account_artifact(client: TestClient) -> None:
    created = _create_artifact(client).json()
    response = client.post(
        "/v1/artifacts:package", json={"ids": [created["id"]]}, headers=OTHER
    )
    assert response.status_code == 404


def test_package_rejects_empty_ids(client: TestClient) -> None:
    response = client.post("/v1/artifacts:package", json={"ids": []}, headers=ACCOUNT)
    assert response.status_code == 422


def test_package_too_large_is_413(tmp_path) -> None:
    settings = _settings(
        tmp_path,
        "db.db",
        artifact_store="filesystem",
        artifact_root=str(tmp_path / "objects"),
        artifact_package_max_bytes=4,
    )
    with TestClient(create_app(settings, token_verifier=verifier())) as client:
        created = _create_artifact(client, content="超过四字节的内容").json()
        response = client.post(
            "/v1/artifacts:package", json={"ids": [created["id"]]}, headers=ACCOUNT
        )
    assert response.status_code == 413
    assert response.json()["code"] == "artifact.package_too_large"
