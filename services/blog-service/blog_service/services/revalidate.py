"""发布事件消费者:通知 Next 按 tag 失效 ISR 缓存。

api-gateway 与 blog-service 都只信任内部密钥;Next 的 /api/revalidate 路由
校验 x-revalidate-secret 后调用 revalidateTag。投递失败抛异常,由 outbox
按退避重试(至少一次语义,revalidateTag 本身幂等)。
"""

from __future__ import annotations

from typing import Any

import httpx
from events.envelope import EventEnvelope

#: 任一文章/专题变更都可能影响这些列表页与聚合产物;单篇/单专题页单独一个 tag
BLOG_TAGS = (
    "blog-posts",
    "blog-taxonomy",
    "blog-series",
    "blog-topics",
    "blog-archive",
    "blog-feed",
    "blog-sitemap",
)


def revalidate_tags(payload: dict[str, Any], event_type: str = "") -> list[str]:
    slug = str(payload.get("slug") or "")
    tags = list(BLOG_TAGS)
    if not slug:
        return tags
    if event_type.startswith("blog.topic."):
        tags.append(f"blog-topic:{slug}")
        return tags
    tags.append(f"blog-post:{slug}")
    topic = payload.get("topic")
    if topic:
        tags.append(f"blog-topic:{topic}")
    return tags


class RevalidateConsumer:
    """outbox handler:POST revalidate_url,非 2xx 视为失败。"""

    def __init__(
        self,
        url: str,
        secret: str,
        *,
        timeout_seconds: float = 5.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = url
        self._secret = secret
        self._client = httpx.AsyncClient(timeout=timeout_seconds, transport=transport)

    async def __call__(self, envelope: EventEnvelope) -> None:
        if not (
            envelope.type.startswith("blog.post.")
            or envelope.type.startswith("blog.topic.")
        ):
            return
        response = await self._client.post(
            self._url,
            json={"tags": revalidate_tags(envelope.payload, envelope.type)},
            headers={"x-revalidate-secret": self._secret},
        )
        if response.status_code >= 400:
            raise RuntimeError(
                f"revalidate 失败:{response.status_code} {response.text[:200]}"
            )

    async def aclose(self) -> None:
        await self._client.aclose()
