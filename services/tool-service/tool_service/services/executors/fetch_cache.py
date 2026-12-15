"""fetch 结果缓存:进程内 LRU(单副本) + Redis(多副本共享)。

对齐主流 cloud agent 的 fetch 缓存语义(如 Claude Code WebFetch 约 15 分钟
缓存):同一 URL 在 TTL 内直接命中,不再出网;TTL 过期后若缓存条目带有
ETag/Last-Modified,下次请求带条件头做一次 304 协商,命中则复用正文并
刷新缓存。后端二选一:

- 配置 `TOOL__REDIS_URL` 时用 Redis(多副本共享、重启不丢);
- 否则用进程内 LRU(有容量上限,防内存无界增长)。

缓存条目统一存「结果信封 + 校验器 + 写入时间」,新鲜度由调用方按
ttl_seconds 判定(所以过期条目仍能保留校验器用于 304 复用)。
"""

from __future__ import annotations

import hashlib
import json
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any, Protocol

from common.logging import get_logger
from redis.asyncio import Redis, from_url

log = get_logger("fetch_cache")

#: 过期条目额外保留的宽限期(秒):在新鲜 TTL 之外再留一会儿用于 304 协商。
REVALIDATE_GRACE_SECONDS = 600
#: Redis key 命名空间前缀。
REDIS_KEY_PREFIX = "tool:fetch:cache:"


class FetchCache(Protocol):
    """fetch 结果缓存后端:get 返回条目(新鲜或过期),新鲜度由调用方判断。"""

    async def get(self, key: str) -> dict[str, Any] | None:
        """取缓存条目;不存在/损坏返回 None。"""

    async def set(self, key: str, entry: dict[str, Any]) -> None:
        """写入缓存条目;entry 必须含 stored_at(float 时间戳)。"""

    async def aclose(self) -> None:
        """释放后端资源。"""


def cache_key(url: str) -> str:
    """URL → 缓存键(sha256 十六进制);URL 原样参与哈希,不做归一化。"""

    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def is_fresh(entry: dict[str, Any], *, now: float, ttl_seconds: float) -> bool:
    """条目是否仍在新鲜窗口内。"""

    try:
        stored_at = float(entry.get("stored_at") or 0)
    except (TypeError, ValueError):
        return False
    return ttl_seconds > 0 and now - stored_at < ttl_seconds


class InMemoryFetchCache:
    """进程内 LRU 缓存(单副本回退);条目过期宽限后移除,容量上限防无界。"""

    def __init__(
        self,
        *,
        max_entries: int = 128,
        ttl_seconds: int = 900,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._entries: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._max_entries = max(1, max_entries)
        self._ttl_seconds = max(0, ttl_seconds)
        self._clock = clock

    async def get(self, key: str) -> dict[str, Any] | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        now = self._clock()
        if is_expired(entry, now=now, ttl_seconds=self._ttl_seconds):
            self._entries.pop(key, None)
            return None
        self._entries.move_to_end(key)
        return entry

    async def set(self, key: str, entry: dict[str, Any]) -> None:
        self._entries[key] = entry
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    async def aclose(self) -> None:
        self._entries.clear()


def is_expired(entry: dict[str, Any], *, now: float, ttl_seconds: float) -> bool:
    """条目是否已过「新鲜 TTL + 宽限期」,过了就没有保留校验器的价值。"""

    try:
        stored_at = float(entry.get("stored_at") or 0)
    except (TypeError, ValueError):
        return True
    return now - stored_at > ttl_seconds + REVALIDATE_GRACE_SECONDS


class RedisFetchCache:
    """Redis 缓存后端(多副本共享);SETEX 的过期时间 = TTL + 宽限期。

    构造方拥有 client;aclose 会关闭连接池(与 RedisRateLimitStore 同约定)。
    """

    def __init__(
        self,
        client: Redis,
        *,
        ttl_seconds: int = 900,
        namespace: str = REDIS_KEY_PREFIX,
    ) -> None:
        self._client = client
        self._namespace = namespace
        self._ttl_seconds = max(0, ttl_seconds)

    def _key(self, key: str) -> str:
        return f"{self._namespace}{key}"

    async def get(self, key: str) -> dict[str, Any] | None:
        try:
            raw = await self._client.get(self._key(key))
        except Exception as exc:  # noqa: BLE001 - 缓存故障按未命中,不阻塞 fetch
            log.warning("fetch cache get failed", error=str(exc))
            return None
        if not raw:
            return None
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    async def set(self, key: str, entry: dict[str, Any]) -> None:
        try:
            await self._client.setex(
                self._key(key),
                self._ttl_seconds + REVALIDATE_GRACE_SECONDS,
                json.dumps(entry, ensure_ascii=False),
            )
        except Exception as exc:  # noqa: BLE001 - 缓存故障不阻塞 fetch
            log.warning("fetch cache set failed", error=str(exc))

    async def aclose(self) -> None:
        await self._client.aclose()


def build_fetch_cache(
    *,
    redis_url: str | None,
    ttl_seconds: int,
    max_entries: int = 128,
) -> FetchCache | None:
    """按配置构造缓存后端;ttl<=0 表示关闭缓存。"""

    if ttl_seconds <= 0:
        return None
    if redis_url:
        return RedisFetchCache(
            from_url(redis_url, decode_responses=True),
            ttl_seconds=ttl_seconds,
        )
    return InMemoryFetchCache(max_entries=max_entries, ttl_seconds=ttl_seconds)
