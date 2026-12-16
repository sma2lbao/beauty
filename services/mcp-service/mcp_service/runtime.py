"""通用 MCP 运行时：SDK server、工具级 scope 过滤与 provider 分发。"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


@dataclass(frozen=True)
class ToolPolicy:
    """工具级权限：平台 scope + 可选的管理员角色。"""

    scope: str
    admin_only: bool = False


class ScopedMCPServer(MCPServer):
    """在 SDK 之上补工具级 scope 过滤；协议与工具 Schema 仍由 SDK 负责。"""

    def __init__(
        self,
        *,
        name: str,
        instructions: str,
        token_verifier: TokenVerifier,
        issuer_url: str,
        resource_url: str,
        tool_policies: dict[str, ToolPolicy],
        **kwargs: Any,
    ) -> None:
        self._tool_policies = tool_policies
        auth = AuthSettings(
            issuer_url=AnyHttpUrl(issuer_url),
            resource_server_url=AnyHttpUrl(resource_url),
            required_scopes=[],
            validate_token_resource=True,
        )
        super().__init__(
            name=name,
            instructions=instructions,
            token_verifier=token_verifier,
            auth=auth,
            **kwargs,
        )

    def _allowed(self, tool_name: str, access: AccessToken | None) -> bool:
        policy = self._tool_policies.get(tool_name)
        if policy is None:
            return access is not None
        if access is None:
            return False
        if policy.scope not in access.scopes:
            return False
        if not policy.admin_only:
            return True
        return (access.claims or {}).get("role") == "admin"

    async def list_tools(self):  # type: ignore[no-untyped-def]
        tools = await super().list_tools()
        access = get_access_token()
        return [tool for tool in tools if self._allowed(tool.name, access)]

    async def call_tool(self, name: str, arguments: dict[str, Any], context=None):  # type: ignore[no-untyped-def,override]
        if name in self._tool_policies and not self._allowed(name, get_access_token()):
            raise ToolError("权限不足：当前 token 没有调用该工具的 scope 或管理员角色")
        return await super().call_tool(name, arguments, context)


class ProviderDispatchMiddleware:
    """按精确路径把请求交给对应 provider 的 SDK 应用，不重写协议负载。"""

    def __init__(
        self,
        app: ASGIApp,
        routes: Iterable[tuple[Iterable[str], ASGIApp]],
        metadata: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self.app = app
        self._metadata = metadata or {}
        self._routes: list[tuple[str, ASGIApp]] = []
        for paths, provider_app in routes:
            for path in paths:
                self._routes.append((path, provider_app))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            path = scope.get("path", "")
            if scope.get("method") in {"GET", "HEAD"} and path in self._metadata:
                await JSONResponse(self._metadata[path])(scope, receive, send)
                return
            for route_path, provider_app in self._routes:
                if path == route_path:
                    await provider_app(scope, receive, send)
                    return
        await self.app(scope, receive, send)


def provider_paths(app: Starlette) -> list[str]:
    return [str(route.path) for route in app.routes if hasattr(route, "path")]


@asynccontextmanager
async def run_provider_lifespans(apps: Iterable[Starlette]) -> AsyncIterator[None]:
    """父应用统一管理每个 SDK 子应用的 lifespan（会话管理器/任务组）。"""
    from contextlib import AsyncExitStack

    async with AsyncExitStack() as stack:
        for app in apps:
            await stack.enter_async_context(app.router.lifespan_context(app))
        yield
