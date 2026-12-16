"""Provider 契约：领域工具实现只依赖这里，不接触协议与 OAuth。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import httpx
from mcp.server.auth.provider import TokenVerifier

from mcp_service.core.config import Settings
from mcp_service.runtime import ScopedMCPServer


@dataclass(frozen=True)
class ProviderContext:
    settings: Settings
    client: httpx.AsyncClient
    resource_url: str
    issuer_url: str
    token_verifier: TokenVerifier


class MCPProvider(Protocol):
    slug: str
    title: str

    def build(self, ctx: ProviderContext) -> ScopedMCPServer: ...
