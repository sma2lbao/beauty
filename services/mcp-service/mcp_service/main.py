"""通用 MCP 接入服务入口。"""

from __future__ import annotations

from contextlib import AsyncExitStack
from typing import Any
from urllib.parse import urlparse

import httpx
from common.service_kit import build_lifespan, create_health_router, create_service_app
from fastapi import FastAPI
from starlette.applications import Starlette

from mcp_service.auth import AccountTokenVerifier
from mcp_service.core.config import Settings
from mcp_service.providers.base import ProviderContext
from mcp_service.providers.registry import PROVIDERS
from mcp_service.runtime import ProviderDispatchMiddleware, provider_paths


async def _ready(_: Any) -> None:
    return None


async def _startup(app: FastAPI) -> None:
    stack = AsyncExitStack()
    for child in app.state.mcp_apps:
        await stack.enter_async_context(child.router.lifespan_context(child))
    app.state.mcp_stack = stack


async def _shutdown(app: FastAPI) -> None:
    stack: AsyncExitStack | None = getattr(app.state, "mcp_stack", None)
    if stack is not None:
        await stack.aclose()
    client: httpx.AsyncClient | None = getattr(app.state, "http_client", None)
    if client is not None:
        await client.aclose()


_lifespan = build_lifespan(startup=_startup, shutdown=_shutdown)


def _build_provider_apps(
    settings: Settings, client: httpx.AsyncClient
) -> tuple[list[Starlette], list[tuple[list[str], Any]], dict[str, dict[str, Any]]]:
    apps: list[Starlette] = []
    routes: list[tuple[list[str], Any]] = []
    metadata: dict[str, dict[str, Any]] = {}
    for provider in PROVIDERS:
        resource_url = settings.public_mcp_base_url.rstrip("/") + "/" + provider.slug
        verifier = AccountTokenVerifier(client, settings, resource_url)
        server = provider.build(
            ProviderContext(
                settings=settings,
                client=client,
                resource_url=resource_url,
                issuer_url=settings.account_issuer_url,
                token_verifier=verifier,
            )
        )
        child = server.streamable_http_app(
            streamable_http_path=f"/mcp/{provider.slug}",
            stateless_http=True,
            max_request_body_size=settings.max_request_body_bytes,
            # 网关后面可能是公网 Host；不使用 SDK 的 localhost DNS 重绑定默认白名单。
            host="0.0.0.0",
        )
        apps.append(child)
        routes.append((provider_paths(child), child))
        resource_path = urlparse(resource_url).path
        metadata[f"/.well-known/oauth-protected-resource{resource_path}"] = {
            "resource": resource_url,
            "authorization_servers": [settings.account_issuer_url.rstrip("/")],
            "scopes_supported": list(getattr(provider, "scopes", ())),
            "bearer_methods_supported": ["header"],
        }
    return apps, routes, metadata


def create_app(
    settings: Settings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """构造应用；测试可注入 transport 模拟 account/blog 上游。"""
    settings = settings or Settings()
    client = httpx.AsyncClient(
        timeout=httpx.Timeout(30.0, connect=5.0),
        transport=transport,
        trust_env=False,
        follow_redirects=False,
    )
    provider_apps, routes, metadata = _build_provider_apps(settings, client)
    health_router = create_health_router(ready_check=_ready)
    application = create_service_app(
        name="mcp-service",
        settings=settings,
        lifespan=_lifespan,
        routers=[(health_router, "")],
        state={
            "mcp_apps": provider_apps,
            "http_client": client,
        },
    )
    application.add_middleware(
        ProviderDispatchMiddleware, routes=routes, metadata=metadata
    )
    return application


app = create_app()
