"""博客 MCP 的账号鉴权与 blog-service 调用封装。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
from common.errors import UnauthorizedError, UpstreamError
from common.security import SECRET_HEADER

from api_gateway.core.config import Settings

from .protocol import MCPPrincipal, ToolFailure


def _base(url: str) -> str:
    return url.rstrip("/")


async def authenticate(
    client: httpx.AsyncClient, settings: Settings, key: str
) -> MCPPrincipal:
    """API Key 或 OAuth token → principal;失败一律 401,不泄漏细节。"""
    if not settings.internal_secret:
        raise UnauthorizedError("mcp.auth_unavailable", "公开 MCP 鉴权未配置")
    try:
        if key.startswith("bm_live_"):
            response = await client.post(
                _base(settings.account_base_url) + "/v1/api-keys/verify",
                json={"key": key},
                headers={SECRET_HEADER: settings.internal_secret},
            )
            if response.status_code != 200:
                raise UnauthorizedError("mcp.unauthorized", "API Key 无效或已吊销")
            body = response.json()
            return MCPPrincipal(
                account_id=str(body["account_id"]),
                api_key_id=str(body.get("api_key_id") or ""),
                scopes=frozenset(body.get("scopes") or []),
                role=str(body.get("role") or "user"),
            )
        response = await client.post(
            _base(settings.account_base_url) + "/v1/oauth/introspect",
            json={"token": key},
            headers={SECRET_HEADER: settings.internal_secret},
        )
        body = response.json() if response.status_code == 200 else {}
        if not body.get("active"):
            raise UnauthorizedError("mcp.unauthorized", "OAuth token 无效或已过期")
        return MCPPrincipal(
            account_id=str(body["account_id"]),
            api_key_id=str(body.get("client_id") or "oauth"),
            scopes=frozenset(str(body.get("scope") or "").split()),
            role=str(body.get("role") or "user"),
        )
    except httpx.HTTPError as exc:
        raise UpstreamError("mcp.auth_unavailable", f"鉴权服务不可达:{exc}") from exc


@dataclass(frozen=True)
class BlogClient:
    """blog-service 调用封装:读走公开 API,写走管理 API。"""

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
        principal: MCPPrincipal,
        *,
        json: dict[str, Any] | None = None,
    ) -> Any:
        if not self.settings.blog_internal_secret:
            raise ToolFailure(
                "博客管理接口未配置(API_GATEWAY__BLOG_INTERNAL_SECRET 为空)"
            )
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
    message = body.get("message") if isinstance(body, dict) else None
    return str(message or f"博客服务返回 HTTP {response.status_code}")
