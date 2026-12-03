"""RSS 2.0 生成(与 apps/blog/scripts/blog-feed.mjs 的输出结构逐项对齐)。

字段/顺序刻意保持不变:标题、链接、guid、pubDate、description、category;
lastBuildDate 取最新一篇文章的日期(没有文章时取当前时间)。
"""

from __future__ import annotations

from datetime import UTC, datetime, time
from email.utils import format_datetime
from xml.sax.saxutils import escape

from blog_service.models.blog import Post


def _text(value: str) -> str:
    return escape(value)


def _attr(value: str) -> str:
    return escape(value, {'"': "&quot;", "'": "&apos;"})


def _pub_date(post: Post) -> str:
    moment = datetime.combine(post.published_on, time.min, tzinfo=UTC)
    return format_datetime(moment, usegmt=True)


def render_feed(
    posts: list[Post],
    *,
    site_url: str,
    site_title: str,
    site_description: str,
    language: str = "zh-CN",
) -> str:
    """把已发布文章渲染成 RSS;posts 需按日期倒序传入。"""
    base = site_url.rstrip("/")
    items: list[str] = []
    for post in posts:
        url = f"{base}/posts/{post.slug}"
        categories = "".join(
            f"      <category>{_text(tag.name)}</category>\n" for tag in post.tags
        )
        items.append(
            "    <item>\n"
            f"      <title>{_text(post.title)}</title>\n"
            f"      <link>{_text(url)}</link>\n"
            f'      <guid isPermaLink="true">{_text(url)}</guid>\n'
            f"      <pubDate>{_pub_date(post)}</pubDate>\n"
            f"      <description>{_text(post.description)}</description>\n"
            f"{categories}"
            "    </item>"
        )
    if posts:
        last_build = _pub_date(posts[0])
    else:
        last_build = format_datetime(datetime.now(UTC), usegmt=True)

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">',
        "  <channel>",
        f"    <title>{_text(site_title)}</title>",
        f"    <link>{_text(base)}</link>",
        f"    <description>{_text(site_description)}</description>",
        f"    <language>{_text(language)}</language>",
        f"    <lastBuildDate>{last_build}</lastBuildDate>",
        f'    <atom:link href="{_attr(f"{base}/feed.xml")}" rel="self" '
        'type="application/rss+xml" />',
        *items,
        "  </channel>",
        "</rss>",
        "",
    ]
    return "\n".join(lines)
