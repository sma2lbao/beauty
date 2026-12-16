"""MCP OAuth 测试夹具:假授权服务器、种子数据与调用替身。"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
from connector_service.models.mcp import MCPConnection
from database.base import Base
from database.session import create_session_factory, session_scope

from tests.conftest import _settings as base_settings

RESOURCE_URL = "http://resource.local/mcp"
ISSUER = "http://as.local"
REDIRECT_URI = "http://api-gateway.local/api/connector/v1/mcp/oauth/callback"
AUTHORIZE_ENDPOINT = f"{ISSUER}/authorize"
TOKEN_ENDPOINT = f"{ISSUER}/token"
REGISTRATION_ENDPOINT = f"{ISSUER}/register"

PRM = {
    "resource": RESOURCE_URL,
    "authorization_servers": [ISSUER],
    "scopes_supported": ["mcp.read"],
}
AS_METADATA = {
    "issuer": ISSUER,
    "authorization_endpoint": AUTHORIZE_ENDPOINT,
    "token_endpoint": TOKEN_ENDPOINT,
    "registration_endpoint": REGISTRATION_ENDPOINT,
    "scopes_supported": ["mcp.read", "mcp.write"],
}
TOKEN_PAYLOAD = {
    "access_token": "access-1",
    "refresh_token": "refresh-1",
    "token_type": "Bearer",
    "expires_in": 3600,
    "scope": "mcp.read",
}


class FakeAuthServer:
    """假授权服务器:PRM / AS 元数据 / 动态注册 / token 端点。"""

    def __init__(
        self,
        *,
        prm: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        registration: dict[str, Any] | None = None,
        token: dict[str, Any] | None = None,
        token_status: int = 200,
    ) -> None:
        self.prm = PRM if prm is None else prm
        self.metadata = AS_METADATA if metadata is None else metadata
        self.registration = (
            {"client_id": "client-1", "client_secret": "client-secret-1"}
            if registration is None
            else registration
        )
        self.token = TOKEN_PAYLOAD if token is None else token
        self.token_status = token_status
        self.seen: list[str] = []
        self.token_forms: list[dict[str, list[str]]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.seen.append(url)
        path = urlsplit(url).path
        if request.method == "GET" and "oauth-protected-resource" in path:
            return httpx.Response(200, json=self.prm)
        if request.method == "GET" and "oauth-authorization-server" in path:
            return httpx.Response(200, json=self.metadata)
        if request.method == "POST" and path == "/register":
            return httpx.Response(201, json=self.registration)
        if request.method == "POST" and path == "/token":
            self.token_forms.append(parse_qs(request.content.decode()))
            return httpx.Response(self.token_status, json=self.token)
        return httpx.Response(404)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)


class FakeMissingMetadata(FakeAuthServer):
    def handler(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(str(request.url))
        return httpx.Response(404)


def settings(tmp_path: Path, **overrides: Any):
    defaults: dict[str, Any] = {
        "mcp_oauth_enabled": True,
        "mcp_oauth_redirect_uri": REDIRECT_URI,
        "mcp_oauth_state_secret": "state-secret",
        "mcp_oauth_timeout_seconds": 2.0,
        "mcp_secret": "mcp-secret",
        "mcp_allowed_hosts": "mcp.example,resource.local,as.local",
    }
    defaults.update(overrides)
    return base_settings(tmp_path, "mcp-oauth.db", **defaults)


async def database(settings_obj):
    factory = create_session_factory(settings_obj.database_url)
    async with factory.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return factory


async def seed_connection(factory, *, status: str | None = None) -> str:
    async with session_scope(factory) as session:
        connection = MCPConnection(
            account_id="t-1",
            name="远程 MCP",
            url=RESOURCE_URL,
            enabled=True,
            auto_approve=True,
            timeout_seconds=5,
            tools_allowlist=[],
            tools_cache=[],
        )
        if status is not None:
            connection.last_status = status
        session.add(connection)
        await session.flush()
        return connection.id
