from __future__ import annotations

from types import SimpleNamespace

from blog_service.services.feed import render_feed


def _post(**overrides):
    tag = SimpleNamespace(name="ts")
    base = dict(
        slug="hello",
        title="Hello & <World>",
        description="描述 <tag>",
        published_on=__import__("datetime").date(2026, 1, 2),
        tags=[tag],
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def test_feed_escapes_xml():
    body = render_feed(
        [_post()],
        site_url="https://blog.example.com/",
        site_title="站点",
        site_description="描述",
    )
    assert "Hello &amp; &lt;World&gt;" in body
    assert "&lt;tag&gt;" in body
    assert "https://blog.example.com/posts/hello" in body
    assert "<lastBuildDate>Fri, 02 Jan 2026 00:00:00 GMT</lastBuildDate>" in body


def test_feed_empty_uses_now():
    body = render_feed(
        [],
        site_url="https://blog.example.com",
        site_title="站点",
        site_description="描述",
    )
    assert "<item>" not in body
    assert "<lastBuildDate>" in body
