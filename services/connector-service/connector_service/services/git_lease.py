"""内部 Git 凭据租约:校验仓库权限并解析 ref,凭据只回给控制面。"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
from common.errors import AppError, NotFoundError
from sqlalchemy.ext.asyncio import AsyncSession

from connector_service.core.clock import as_utc, utcnow
from connector_service.core.config import Settings
from connector_service.core.crypto import decrypt_credentials
from connector_service.core.http import open_client
from connector_service.providers.base import Credentials
from connector_service.providers.errors import REAUTH_ERROR_CODES, ProviderError
from connector_service.repositories import ConnectionRepository
from connector_service.schemas.connections import ConnectionStatus
from connector_service.services import connections as connections_service
from connector_service.services.apps import provider_for_account


async def issue_git_lease(
    session: AsyncSession,
    settings: Settings,
    *,
    account_id: str,
    provider_name: str,
    repository: str,
    ref: str | None,
    ttl_seconds: int,
    transport: httpx.AsyncBaseTransport | None,
) -> dict[str, Any]:
    provider, conn, credentials = await active_git_credentials(
        session,
        settings,
        account_id=account_id,
        provider_name=provider_name,
        transport=transport,
    )
    async with open_client(settings, transport) as client:
        try:
            resolved = await provider.resolve_git_ref(
                credentials, repository, ref, client
            )
        except ProviderError as exc:
            raise git_failure(exc, conn.id) from exc
        except httpx.HTTPError as exc:
            raise upstream_unavailable(conn.id) from exc
    now = utcnow()
    lease_expires = now + timedelta(seconds=ttl_seconds)
    expires_at = lease_expires
    if credentials.expires_at is not None:
        cred_expires = as_utc(credentials.expires_at)
        expires_at = min(lease_expires, cred_expires)
    conn.last_error_code = None
    conn.last_checked_at = now
    await session.flush()
    return {
        "provider": provider.name,
        "repository": resolved["repository"],
        "remote_url": resolved["remote_url"],
        "username": "x-access-token",
        "password": credentials.access_token,
        "expires_at": expires_at,
        "resolved_commit": resolved["resolved_commit"],
        "branch": resolved.get("branch"),
        "base_commit": resolved.get("base_commit"),
        "fetch_refs": list(resolved.get("fetch_refs") or []),
        "hosts": list(provider.credential_hosts),
    }


async def active_git_credentials(
    session: AsyncSession,
    settings: Settings,
    *,
    account_id: str,
    provider_name: str,
    transport: httpx.AsyncBaseTransport | None,
):
    """解析账号的 active 连接并刷新凭据;失败映射成统一 Git 错误。"""
    provider = await provider_for_account(session, settings, account_id, provider_name)
    conn = await ConnectionRepository(session).latest_active(account_id, provider.name)
    if conn is None:
        raise NotFoundError(
            "connector.connection_missing",
            f"尚未连接 {provider.display_name}",
            details={"provider": provider.name},
        )
    if not conn.enabled or conn.status != ConnectionStatus.ACTIVE.value:
        raise _GitLeaseFailure(
            "connector.invalid_state",
            f"连接状态 {conn.status} 不可用于 Git 租约",
            409,
            {"connection_id": conn.id, "status": conn.status},
        )
    try:
        conn = await connections_service.refresh_if_expiring(
            session, settings, account_id, conn, transport
        )
    except ProviderError as exc:
        raise git_failure(exc, conn.id) from exc
    payload = decrypt_credentials(settings.credential_secret, conn.credentials)
    credentials = Credentials.from_payload(payload)
    return provider, conn, credentials


def git_failure(exc: ProviderError, connection_id: str) -> AppError:
    status = 409 if exc.code in REAUTH_ERROR_CODES else 502
    if exc.code == "connector.git_unsupported":
        status = 400
    return _GitLeaseFailure(
        exc.code,
        exc.message,
        status,
        {"connection_id": connection_id, "hint": exc.hint},
    )


def upstream_unavailable(connection_id: str) -> AppError:
    return _GitLeaseFailure(
        "connector.upstream_unavailable",
        "GitHub 接口不可达",
        502,
        {"connection_id": connection_id},
    )


class _GitLeaseFailure(AppError):
    def __init__(
        self,
        code: str,
        message: str,
        status: int,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(code, message, details=details)
        self.status = status
