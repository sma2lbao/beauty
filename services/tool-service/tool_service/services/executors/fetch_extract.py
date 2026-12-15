"""fetch 正文抽取:HTML→Markdown(剥噪声)、PDF→纯文本、链接与元数据。

主流 cloud agent 的 fetch/web_read 都是「阅读器」而非「raw GET」:返回
抽取后的正文(Markdown)、标题与少量出链,而不是整页 HTML 截断。本模块
把这一层补齐(设计对齐 Claude Code WebFetch / Manus WebFetch_v2 的形态):

- HTML:剥 script/style/nav/footer/aside 等噪声节点,优先取 <main>/<article>
  正文容器,Markdown 化(ATX 标题、列表、代码块、链接);
- PDF:pypdf 抽纯文本(按页上限与字符上限截断);
- 其他文本类型(JSON/XML/Markdown/纯文本)原样返回,不做抽取;
- 元数据:title / og:title、description / og:description;
- 链接:正文内的出链按出现顺序去重,绝对化后限量返回,供模型发现「下一跳」。

抽取是尽力而为:任何失败都回退到原始文本,不让抽取层把 fetch 变成错误。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urljoin

from bs4 import BeautifulSoup

#: 视为「可抽取的 HTML」的 content-type 前缀/精确值。
HTML_CONTENT_TYPES = ("text/html", "application/xhtml+xml")
#: PDF 的 content-type(精确匹配,含 charset 前缀截断后比较)。
PDF_CONTENT_TYPE = "application/pdf"
#: 抽取出的 Markdown 字符上限(与 MAX_FETCH_TEXT_CHARS 同口径)。
MAX_EXTRACT_CHARS = 20_000
#: 返回给模型的出链数量上限。
MAX_LINKS = 30
#: 单条链接 href/text 的字符上限。
MAX_LINK_CHARS = 2048
#: 单条链接 text 的字符上限。
MAX_LINK_TEXT_CHARS = 200
#: PDF 抽取的页数上限(超大文档按页截断,防长耗时)。
MAX_PDF_PAGES = 80
#: 正文容器候选标签(按优先级)。
_MAIN_TAGS = ("main", "article")
#: 噪声标签:整体删除,不进正文。
_NOISE_TAGS = (
    "script",
    "style",
    "noscript",
    "nav",
    "header",
    "footer",
    "aside",
    "form",
    "iframe",
    "svg",
    "template",
)
#: 噪声 role 属性值(ARIA 地标中与正文无关的)。
_NOISE_ROLES = ("navigation", "banner", "complementary", "contentinfo", "search")
#: class/id 里命中即视为噪声的常见命名(前缀匹配,小写)。
_NOISE_NAME_PREFIXES = (
    "nav",
    "menu",
    "sidebar",
    "footer",
    "header-bar",
    "breadcrumb",
    "comment",
    "advert",
    "promo",
    "banner",
    "cookie",
    "modal",
    "popup",
    "pagination",
    "social",
    "share",
    "related",
)


@dataclass(slots=True)
class ExtractedPage:
    """抽取结果;markdown 为主内容,links/title/description 供引用与导航。"""

    markdown: str = ""
    title: str | None = None
    description: str | None = None
    links: list[dict[str, str]] = field(default_factory=list)
    truncated: bool = False
    pdf_pages: int | None = None


def _normalized_content_type(content_type: str) -> str:
    """content-type 去参数、小写;空值返回空串。"""

    return (content_type or "").split(";")[0].strip().lower()


def is_html_content(content_type: str) -> bool:
    """content-type 是否为可抽取的 HTML。"""

    normalized = _normalized_content_type(content_type)
    return any(
        normalized == prefix or normalized.startswith(prefix + "/")
        for prefix in HTML_CONTENT_TYPES
    ) or normalized.startswith("text/html")


def is_pdf_content(content_type: str) -> bool:
    """content-type 是否为 PDF。"""

    return _normalized_content_type(content_type) == PDF_CONTENT_TYPE


def _strip_noise(soup: BeautifulSoup) -> None:
    """删噪声节点:标签名、role 与常见 class/id 命中即删(尽力而为)。"""

    for tag in soup.find_all(_NOISE_TAGS):
        tag.decompose()
    for tag in soup.find_all(attrs={"role": True}):
        if (tag.get("role") or "").strip().lower() in _NOISE_ROLES:
            tag.decompose()
    for tag in soup.find_all(True):
        classes = list(tag.get("class") or [])
        name = " ".join(classes + [str(tag.get("id") or "")]).lower()
        if name and any(
            part.startswith(prefix)
            for part in name.replace(",", " ").split()
            for prefix in _NOISE_NAME_PREFIXES
        ):
            tag.decompose()


def _meta_content(soup: BeautifulSoup, names: tuple[str, ...]) -> str | None:
    """取 meta 标签的 content(og:/name/description 等候选按序返回)。"""

    for name in names:
        tag = soup.find("meta", attrs={"name": name}) or soup.find(
            "meta", attrs={"property": name}
        )
        if tag is None:
            continue
        content = (tag.get("content") or "").strip()
        if content:
            return content
    return None


def _pick_title(soup: BeautifulSoup) -> str | None:
    title = soup.find("title") if soup.find("title") is not None else None
    if title is not None and title.get_text(strip=True):
        return title.get_text(strip=True)[: MAX_LINK_TEXT_CHARS * 2]
    og = _meta_content(soup, ("og:title",))
    return og[: MAX_LINK_TEXT_CHARS * 2] if og else None


def _collect_links(node: BeautifulSoup, base_url: str) -> list[dict[str, str]]:
    """收集正文内出链:绝对化、去重、限量;文本为锚文本。"""

    links: list[dict[str, str]] = []
    seen: set[str] = set()
    for anchor in node.find_all("a", href=True):
        href = urljoin(base_url, str(anchor["href"]).strip())
        if not href.startswith(("http://", "https://")):
            continue
        if href in seen:
            continue
        seen.add(href)
        text = " ".join(anchor.get_text(" ", strip=True).split())
        links.append(
            {
                "href": href[:MAX_LINK_CHARS],
                "text": text[:MAX_LINK_TEXT_CHARS],
            }
        )
        if len(links) >= MAX_LINKS:
            break
    return links


def extract_html(html: str, content_type: str, base_url: str) -> ExtractedPage | None:
    """HTML→Markdown 抽取;入参是已按 charset 解码的文本,解析失败返回 None。"""

    try:
        soup = BeautifulSoup(html, "html.parser")
    except Exception:  # noqa: BLE001 - 解析失败回退 raw
        return None
    page = ExtractedPage()
    page.title = _pick_title(soup)
    page.description = _meta_content(
        soup, ("description", "og:description", "twitter:description")
    )
    _strip_noise(soup)
    node = None
    for tag in _MAIN_TAGS:
        found = soup.find(tag)
        if found is not None:
            node = found
            break
    if node is None:
        node = soup.body if soup.body is not None else soup
    page.links = _collect_links(node, base_url)
    try:
        from markdownify import MarkdownConverter

        markdown = MarkdownConverter(
            heading_style="ATX", bullets="-", strip=True
        ).convert_soup(node)
    except Exception:  # noqa: BLE001 - 转换失败回退纯文本
        markdown = node.get_text("\n", strip=True)
    markdown = markdown.strip()
    if not markdown:
        return None
    if len(markdown) > MAX_EXTRACT_CHARS:
        markdown = markdown[:MAX_EXTRACT_CHARS]
        page.truncated = True
    page.markdown = markdown
    return page


def extract_pdf(body: bytes) -> ExtractedPage | None:
    """PDF→纯文本;失败或空文本返回 None(调用方按不支持内容报错)。"""

    try:
        from pypdf import PdfReader

        reader = PdfReader(__import__("io").BytesIO(body))
    except Exception:  # noqa: BLE001 - 损坏/加密的 PDF 回退错误路径
        return None
    chunks: list[str] = []
    total = 0
    pages = min(len(reader.pages), MAX_PDF_PAGES)
    for page_index in range(pages):
        try:
            text = (reader.pages[page_index].extract_text() or "").strip()
        except Exception:  # noqa: BLE001 - 单页失败跳过
            continue
        if not text:
            continue
        chunks.append(text)
        total += len(text)
        if total >= MAX_EXTRACT_CHARS:
            break
    markdown = "\n\n".join(chunks).strip()
    if not markdown:
        return None
    truncated = len(markdown) > MAX_EXTRACT_CHARS
    if truncated:
        markdown = markdown[:MAX_EXTRACT_CHARS]
    return ExtractedPage(
        markdown=markdown,
        truncated=truncated or pages < len(reader.pages),
        pdf_pages=len(reader.pages),
    )
