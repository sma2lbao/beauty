"""workspace-service 调 connector-service 的内部 Git 租约客户端。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

import httpx
from common.errors import AppError, UpstreamError
from common.security.internal_secret import ACCOUNT_HEADER, SECRET_HEADER

from workspace_service.core.config import Settings


@dataclass(frozen=True)
class GitLease:
    provider: str
    repository: str
    remote_url: str
    username: str
    password: str = field(repr=False)
    resolved_commit: str
    expires_at: str | None = None
    branch: str | None = None
    base_commit: str | None = None
    fetch_refs: tuple[str, ...] = ()
    hosts: tuple[str, ...] = ()


class GitLeaseClient(Protocol):
    async def lease(
        self,
        account_id: str,
        *,
        provider: str,
        repository: str,
        ref: str | None,
        ttl_seconds: int,
    ) -> GitLease: ...

    async def aclose(self) -> None: ...


class LeaseHttpError(AppError):
    def __init__(self, code: str, message: str, status: int) -> None:
        super().__init__(code, message)
        self.status = status


class HttpGitLeaseClient:
    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._secret = settings.connector_internal_secret
        self._client = httpx.AsyncClient(
            base_url=settings.connector_base_url.rstrip("/"),
            timeout=30.0,
            transport=transport,
        )

    async def lease(
        self,
        account_id: str,
        *,
        provider: str,
        repository: str,
        ref: str | None,
        ttl_seconds: int,
    ) -> GitLease:
        if not self._secret:
            raise UpstreamError(
                "connector.internal_secret_missing",
                "workspace-service 未配置 connector 内部密钥",
            )
        headers = {SECRET_HEADER: self._secret, ACCOUNT_HEADER: account_id}
        payload = {
            "provider": provider,
            "repository": repository,
            "ref": ref,
            "ttl_seconds": ttl_seconds,
            "operation": "read",
        }
        try:
            response = await self._client.post(
                "/v1/internal/git/lease", json=payload, headers=headers
            )
        except httpx.HTTPError as exc:
            raise UpstreamError(
                "workspace.repo_lease_unavailable", "连接器服务不可达"
            ) from exc
        if response.status_code != 200:
            try:
                body = response.json()
            except ValueError:
                body = {}
            code = str(body.get("code") or "workspace.repo_lease_failed")
            message = str(body.get("message") or "Git 仓库租约失败")
            raise LeaseHttpError(code, message, response.status_code)
        body = response.json()
        return GitLease(
            provider=str(body["provider"]),
            repository=str(body["repository"]),
            remote_url=str(body["remote_url"]),
            username=str(body.get("username") or "x-access-token"),
            password=str(body["password"]),
            resolved_commit=str(body["resolved_commit"]),
            expires_at=body.get("expires_at"),
            branch=body.get("branch"),
            base_commit=body.get("base_commit"),
            fetch_refs=tuple(body.get("fetch_refs") or ()),
            hosts=tuple(body.get("hosts") or ()),
        )

    async def aclose(self) -> None:
        await self._client.aclose()
