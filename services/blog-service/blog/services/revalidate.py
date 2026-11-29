"""发布事件消费者:通知 Next 按 tag 失效 ISR 缓存。

api-gateway 与 blog-service 都只信任内部密钥;Next 的 /api/revalidate 路由
校验 x-revalidate-secret 后调用 revalidateTag。投递失败抛异常,由 outbox
按退避重试(至少一次语义,revalidateTag 本身幂等)。
"""

from __future__ import annotations

from typing import Any

import httpx
from events.envelope import EventEnvelope

#: 任一文章变更都可能影响这五个列表页/聚合产物;单篇页单独一个 tag
BLOG_TAGS = (
    "blog-posts",
    "blog-taxonomy",
    "blog-series",
    "blog-archive",
    "blog-feed",
    "blog-sitemap",
)


def revalidate_tags(payload: dict[str, Any]) -> list[str]:
    slug = str(payload.get("slug") or "")
    tags = list(BLOG_TAGS)
    if slug:
        tags.append(f"blog-post:{slug}")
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
        if not envelope.type.startswith("blog.post."):
            return
        response = await self._client.post(
            self._url,
            json={"tags": revalidate_tags(envelope.payload)},
            headers={"x-revalidate-secret": self._secret},
        )
        if response.status_code >= 400:
            raise RuntimeError(
                f"revalidate 失败:{response.status_code} {response.text[:200]}"
            )

    async def aclose(self) -> None:
        await self._client.aclose()
