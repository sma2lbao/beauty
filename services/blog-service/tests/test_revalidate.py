from __future__ import annotations

import asyncio
import json

import httpx
from blog_service.services.revalidate import RevalidateConsumer, revalidate_tags
from events.envelope import EventEnvelope


def test_tags_include_post_slug():
    tags = revalidate_tags({"slug": "hello"})
    assert "blog-post:hello" in tags
    assert "blog-feed" in tags


def test_consumer_posts_tags():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["secret"] = request.headers.get("x-revalidate-secret")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200)

    async def run() -> None:
        consumer = RevalidateConsumer(
            "https://blog.example.com/api/revalidate",
            "s3cret",
            transport=httpx.MockTransport(handler),
        )
        envelope = EventEnvelope.create("blog.post.published.v1", {"slug": "hello"})
        await consumer(envelope)
        await consumer.aclose()

    asyncio.run(run())
    assert seen["url"] == "https://blog.example.com/api/revalidate"
    assert seen["secret"] == "s3cret"
    assert "blog-post:hello" in seen["body"]["tags"]


def test_consumer_ignores_other_events_and_raises_on_error():
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(500, text="boom")

    async def run() -> None:
        consumer = RevalidateConsumer(
            "https://blog.example.com/api/revalidate",
            "s3cret",
            transport=httpx.MockTransport(handler),
        )
        other = EventEnvelope.create("other.event.happened.v1", {})
        await consumer(other)
        envelope = EventEnvelope.create("blog.post.published.v1", {"slug": "x"})
        try:
            await consumer(envelope)
        except RuntimeError as exc:
            assert "500" in str(exc)
        else:  # pragma: no cover
            raise AssertionError("应当抛错")
        await consumer.aclose()

    asyncio.run(run())
    assert calls == [1]
