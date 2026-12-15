"""fetch 正文抽取:HTML→Markdown、噪声剥离、出链、PDF 文本与回退路径。

全部零网络:HTML 用内联样本,PDF 用程序拼装的最小 PDF(带文本层),
回退路径用坏 HTML/空 PDF 校验「抽取尽力而为,失败不把 fetch 变错误」的边界。
"""

from __future__ import annotations

import httpx
import pytest
from tool_service.services.executors.fetch import FetchClient, FetchError
from tool_service.services.executors.fetch_extract import (
    MAX_LINKS,
    extract_html,
    is_html_content,
    is_pdf_content,
)

PUBLIC_IP = "93.184.216.34"

HTML_PAGE = """<!doctype html>
<html>
<head>
  <title>AI 基建周报</title>
  <meta name="description" content="第 42 期周报">
  <script>tracking.js</script>
</head>
<body>
  <nav><a href="/nav">导航</a></nav>
  <script>noise()</script>
  <main>
    <h1>AI 基建周报</h1>
    <p>本期讲 <strong>网关</strong> 与 <a href="/posts/gateway">网关实录</a>。</p>
    <ul><li>限流切 Redis</li><li>链路追踪</li></ul>
    <pre><code>SELECT 1</code></pre>
  </main>
  <aside class="sidebar"><a href="/ads">广告</a></aside>
  <footer>copyright</footer>
</body>
</html>""".encode()


async def _public_resolver(host: str, port: int) -> list[str]:
    return [PUBLIC_IP]


def _client(handler, **kwargs) -> FetchClient:
    return FetchClient(
        transport=httpx.MockTransport(handler),
        resolver=_public_resolver,
        **kwargs,
    )


def _respond(status: int, *, body: bytes = b"", headers: dict[str, str] | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, content=body, headers=headers or {})

    return handler


def _build_pdf(text: str) -> bytes:
    """拼一个带文本层的最小 PDF(xref 按字节偏移计算,pypdf 可解析)。"""

    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length "
        + str(len(stream)).encode()
        + b" >>\nstream\n"
        + stream
        + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{index} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref_at = len(out)
    out += b"xref\n0 " + str(len(objects) + 1).encode() + b"\n"
    out += b"0000000000 65535 f \n"
    for offset in offsets[1:]:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        b"trailer\n<< /Size "
        + str(len(objects) + 1).encode()
        + b" /Root 1 0 R >>\nstartxref\n"
        + str(xref_at).encode()
        + b"\n%%EOF"
    )
    return bytes(out)


async def test_fetch_extracts_html_to_markdown() -> None:
    client = _client(
        _respond(
            200, body=HTML_PAGE, headers={"content-type": "text/html; charset=utf-8"}
        )
    )
    try:
        result = await client.get("https://example.com/weekly")
    finally:
        await client.aclose()

    assert result["status"] == 200
    assert result["extracted"] is True
    assert result["title"] == "AI 基建周报"
    assert result["description"] == "第 42 期周报"
    text = result["text"]
    assert "AI 基建周报" in text
    assert "网关" in text
    assert "限流切 Redis" in text
    assert "SELECT 1" in text
    # 噪声节点整体剥除
    assert "tracking.js" not in text
    assert "copyright" not in text
    assert "广告" not in text
    assert "导航" not in text
    # 出链:相对链接绝对化
    assert result["links"] == [
        {"href": "https://example.com/posts/gateway", "text": "网关实录"}
    ]
    assert result["truncated"] is False


async def test_fetch_html_links_capped_and_deduped() -> None:
    rows = "".join(
        f'<li><a href="/item-{i}">条目 {i}</a> 与 <a href="/item-{i}">重复 {i}</a></li>'
        for i in range(40)
    )
    page = f"<html><body><main><ul>{rows}</ul></main></body></html>".encode()
    client = _client(_respond(200, body=page, headers={"content-type": "text/html"}))
    try:
        result = await client.get("https://example.com/list")
    finally:
        await client.aclose()

    assert len(result["links"]) == MAX_LINKS
    hrefs = [link["href"] for link in result["links"]]
    assert len(set(hrefs)) == MAX_LINKS
    assert result["links"][0]["href"] == "https://example.com/item-0"


async def test_fetch_extracts_pdf_text() -> None:
    pdf = _build_pdf("Hello PDF")
    client = _client(
        _respond(200, body=pdf, headers={"content-type": "application/pdf"})
    )
    try:
        result = await client.get("https://example.com/paper")
    finally:
        await client.aclose()

    assert result["extracted"] is True
    assert "Hello PDF" in result["text"]
    assert result["pdf_pages"] == 1
    assert result["title"] is None
    assert result["links"] == []


async def test_fetch_pdf_without_text_layer_rejected() -> None:
    pdf = _build_pdf("")
    client = _client(
        _respond(200, body=pdf, headers={"content-type": "application/pdf"})
    )
    try:
        with pytest.raises(FetchError) as excinfo:
            await client.get("https://example.com/scan")
    finally:
        await client.aclose()

    assert excinfo.value.code == "tool.unsupported_content"


async def test_fetch_bad_pdf_rejected() -> None:
    client = _client(
        _respond(200, body=b"not a pdf", headers={"content-type": "application/pdf"})
    )
    try:
        with pytest.raises(FetchError) as excinfo:
            await client.get("https://example.com/broken")
    finally:
        await client.aclose()

    assert excinfo.value.code == "tool.unsupported_content"


async def test_fetch_extraction_off_returns_raw_html() -> None:
    client = _client(
        _respond(200, body=HTML_PAGE, headers={"content-type": "text/html"}),
        extract=False,
    )
    try:
        result = await client.get("https://example.com/raw")
    finally:
        await client.aclose()

    assert result["extracted"] is False
    assert result["title"] is None
    assert result["links"] == []
    assert "tracking.js" in result["text"]


async def test_fetch_markdown_truncates_at_char_limit() -> None:
    filler = "".join(f"<p>段落内容{'x' * 500}</p>" for _ in range(60))
    page = f"<html><body><main>{filler}</main></body></html>".encode()
    client = _client(_respond(200, body=page, headers={"content-type": "text/html"}))
    try:
        result = await client.get("https://example.com/long")
    finally:
        await client.aclose()

    assert result["truncated"] is True
    assert len(result["text"]) == 20_000


async def test_fetch_extraction_falls_back_to_raw_text() -> None:
    # 非法 HTML 片段:BeautifulSoup 能解析出文本,但若无正文则回退原始文本
    client = _client(_respond(200, body=b"<", headers={"content-type": "text/html"}))
    try:
        result = await client.get("https://example.com/frag")
    finally:
        await client.aclose()

    assert result["text"] != ""
    assert result["status"] == 200


def test_content_type_detection() -> None:
    assert is_html_content("text/html; charset=utf-8") is True
    assert is_html_content("application/xhtml+xml") is True
    assert is_html_content("text/plain") is False
    assert is_pdf_content("application/pdf") is True
    assert is_pdf_content("application/pdf; charset=binary") is True
    assert is_pdf_content("application/octet-stream") is False


def test_extract_html_none_on_empty_body() -> None:
    assert extract_html(b"", "text/html", "https://example.com/") is None
