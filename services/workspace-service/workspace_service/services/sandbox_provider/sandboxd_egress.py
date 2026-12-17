"""sandboxd 出网审计事件读取(从 sandboxd.py 分出以控制体量)。

对应 sandboxd 控制面:
- `GET /v1/sandboxes/{id}/egress-events?since=&limit=`;
- `GET /v1/sandboxes/{id}/egress-stats`。

sandboxd 已不存在的沙箱按空页/空统计处理,方便拉取与销毁路径幂等。
"""

from __future__ import annotations

from typing import Any

from common.errors import UpstreamError

#: 单页最多条数(与 sandboxd 控制面上限一致)
MAX_EVENTS_PAGE = 500


class SandboxdEgressMixin:
    """供 SandboxdProvider 混入的出网事件/统计读取方法。"""

    @property
    def supports_egress_events(self) -> bool:
        """声明支持 allowlist 的 sandboxd 同时提供 egress-events 拉取接口。"""
        return bool(self.supports_egress_allowlist)  # type: ignore[attr-defined]

    async def egress_events(
        self, name: str, *, since: int = 0, limit: int = 200
    ) -> dict[str, Any]:
        """拉取沙箱的一页出网事件;运行时已不存在时返回空页。"""
        sandbox_id = await self._require_id(name)  # type: ignore[attr-defined]
        params = {
            "since": max(0, int(since)),
            "limit": max(1, min(int(limit), MAX_EVENTS_PAGE)),
        }
        response = await self._request(  # type: ignore[attr-defined]
            "GET",
            f"/v1/sandboxes/{sandbox_id}/egress-events",
            name=name,
            params=params,
        )
        if response.status_code == 404:
            self._ids.pop(name, None)  # type: ignore[attr-defined]
            return {"events": [], "next_cursor": params["since"], "has_more": False}
        if response.status_code >= 400:
            self._raise_status(response, name)  # type: ignore[attr-defined]
        data = await self._json(response, name=name)  # type: ignore[attr-defined]
        if not isinstance(data, dict) or not isinstance(data.get("events"), list):
            raise UpstreamError(
                "sandbox.provider_error",
                "sandboxd egress-events 返回了非法响应",
                details={"sandbox_name": name},
            )
        return data

    async def egress_stats(self, name: str) -> dict[str, Any]:
        """读取沙箱当前累计出网统计;运行时已不存在时返回空对象。"""
        sandbox_id = await self._require_id(name)  # type: ignore[attr-defined]
        response = await self._request(  # type: ignore[attr-defined]
            "GET",
            f"/v1/sandboxes/{sandbox_id}/egress-stats",
            name=name,
        )
        if response.status_code == 404:
            self._ids.pop(name, None)  # type: ignore[attr-defined]
            return {}
        if response.status_code >= 400:
            self._raise_status(response, name)  # type: ignore[attr-defined]
        data = await self._json(response, name=name)  # type: ignore[attr-defined]
        if not isinstance(data, dict):
            raise UpstreamError(
                "sandbox.provider_error",
                "sandboxd egress-stats 返回了非法响应",
                details={"sandbox_name": name},
            )
        return data
