"""MCP OAuth 资源服务：把 account-service 的 API Key/OAuth 校验适配给 SDK。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
from common.security import SECRET_HEADER
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier

from mcp_service.core.config import Settings


@dataclass(frozen=True)
class Principal:
    account_id: str
    api_key_id: str
    scopes: frozenset[str]
    role: str = "user"

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def _base(url: str) -> str:
    return url.rstrip("/")


class AccountTokenVerifier(TokenVerifier):
    """用 account-service 校验 Bearer token，并绑定到当前 provider 的 resource。"""

    def __init__(
        self, client: httpx.AsyncClient, settings: Settings, resource_url: str
    ) -> None:
        self._client = client
        self._settings = settings
        self._resource_url = resource_url

    async def verify_token(self, token: str) -> AccessToken | None:
        if not self._settings.account_internal_secret:
            return None
        if token.startswith("bm_live_"):
            body = await self._post("/v1/api-keys/verify", {"key": token})
            if body is None or body.get("account_id") is None:
                return None
            scopes = set(body.get("scopes") or [])
            account_id = str(body["account_id"])
            return AccessToken(
                token=token,
                client_id=str(body.get("api_key_id") or "api-key"),
                scopes=sorted(scopes),
                resource=self._resource_url,
                subject=account_id,
                claims={
                    "account_id": account_id,
                    "api_key_id": str(body.get("api_key_id") or ""),
                    "role": str(body.get("role") or "user"),
                },
            )

        body = await self._post("/v1/oauth/introspect", {"token": token})
        if body is None or not body.get("active"):
            return None
        account_id = str(body.get("account_id") or "")
        if not account_id:
            return None
        scopes = set(str(body.get("scope") or "").split())
        return AccessToken(
            token=token,
            client_id=str(body.get("client_id") or "oauth"),
            scopes=sorted(scopes),
            expires_at=body.get("exp"),
            resource=self._resource_url,
            subject=account_id,
            claims={
                "account_id": account_id,
                "api_key_id": str(body.get("client_id") or "oauth"),
                "role": str(body.get("role") or "user"),
            },
        )

    async def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        try:
            response = await self._client.post(
                _base(self._settings.account_base_url) + path,
                json=payload,
                headers={SECRET_HEADER: self._settings.account_internal_secret},
            )
        except httpx.HTTPError:
            return None
        if response.status_code != 200:
            return None
        try:
            body = response.json()
        except ValueError:
            return None
        return body if isinstance(body, dict) else None


def current_principal() -> Principal:
    """从 SDK 鉴权上下文取当前调用主体；工具只在已鉴权请求内执行。"""
    access = get_access_token()
    if access is None:
        raise RuntimeError("MCP request has no authenticated principal")
    claims = access.claims or {}
    account_id = str(claims.get("account_id") or access.subject or "")
    if not account_id:
        raise RuntimeError("MCP access token has no account_id")
    return Principal(
        account_id=account_id,
        api_key_id=str(claims.get("api_key_id") or access.client_id),
        scopes=frozenset(access.scopes),
        role=str(claims.get("role") or "user"),
    )
