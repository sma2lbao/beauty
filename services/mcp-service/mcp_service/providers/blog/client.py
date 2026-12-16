"""博客领域服务客户端：公开读走公开 API，写走管理 API。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
from common.security import SECRET_HEADER

from mcp_service.auth import Principal
from mcp_service.core.config import Settings


class ToolFailure(Exception):
    """工具级业务失败，最终转成 isError 结果。"""


def _base(url: str) -> str:
    return url.rstrip("/")


@dataclass(frozen=True)
class BlogClient:
    client: httpx.AsyncClient
    settings: Settings

    def _url(self, path: str) -> str:
        return _base(self.settings.blog_base_url) + "/v1/blog/" + path

    async def public_get(
        self, path: str, *, params: dict[str, Any] | None = None
    ) -> Any:
        return await self._request("GET", self._url(path), params=params)

    async def admin_request(
        self,
        method: str,
        path: str,
        principal: Principal,
        *,
        json: dict[str, Any] | None = None,
    ) -> Any:
        if not self.settings.blog_internal_secret:
            raise ToolFailure("博客管理接口未配置")
        headers = {
            SECRET_HEADER: self.settings.blog_internal_secret,
            "X-Account-Id": principal.account_id,
            "X-Api-Key-Id": principal.api_key_id,
        }
        return await self._request(
            method, self._url("admin/" + path), json=json, headers=headers
        )

    async def _request(
        self,
        method: str,
        url: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        try:
            response = await self.client.request(
                method, url, json=json, params=params, headers=headers
            )
        except httpx.HTTPError as exc:
            raise ToolFailure(f"博客服务不可达:{exc}") from exc
        if response.status_code >= 400:
            raise ToolFailure(_error_message(response))
        if response.status_code == 204 or not response.content:
            return {}
        return response.json()


def _error_message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        body = {}
    if isinstance(body, dict):
        detail = body.get("detail")
        if isinstance(detail, dict):
            message = detail.get("message")
            current = detail.get("details", {}).get("current_version")
            if message and current is not None:
                return f"{message}（current_version={current}）"
            if message:
                return str(message)
        message = body.get("message")
        if message:
            current = (body.get("details") or {}).get("current_version")
            if current is not None:
                return f"{message}（current_version={current}）"
            return str(message)
    return f"博客服务返回 HTTP {response.status_code}"
