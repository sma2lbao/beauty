"""Git 仓库/分支目录:给 Web 选择器枚举连接器可访问的仓库与分支。"""

from __future__ import annotations

from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from connector_service.core.config import Settings
from connector_service.core.http import open_client
from connector_service.providers.errors import ProviderError
from connector_service.services.git_lease import (
    active_git_credentials,
    git_failure,
    upstream_unavailable,
)


async def list_repositories(
    session: AsyncSession,
    settings: Settings,
    *,
    account_id: str,
    provider_name: str,
    query: str | None,
    transport: httpx.AsyncBaseTransport | None,
) -> list[dict[str, Any]]:
    provider, conn, credentials = await active_git_credentials(
        session,
        settings,
        account_id=account_id,
        provider_name=provider_name,
        transport=transport,
    )
    async with open_client(settings, transport) as client:
        try:
            return await provider.list_git_repositories(credentials, query, client)
        except ProviderError as exc:
            raise git_failure(exc, conn.id) from exc
        except httpx.HTTPError as exc:
            raise upstream_unavailable(conn.id) from exc


async def list_branches(
    session: AsyncSession,
    settings: Settings,
    *,
    account_id: str,
    provider_name: str,
    repository: str,
    query: str | None,
    transport: httpx.AsyncBaseTransport | None,
) -> list[dict[str, Any]]:
    provider, conn, credentials = await active_git_credentials(
        session,
        settings,
        account_id=account_id,
        provider_name=provider_name,
        transport=transport,
    )
    async with open_client(settings, transport) as client:
        try:
            return await provider.list_git_branches(
                credentials, repository, query, client
            )
        except ProviderError as exc:
            raise git_failure(exc, conn.id) from exc
        except httpx.HTTPError as exc:
            raise upstream_unavailable(conn.id) from exc
