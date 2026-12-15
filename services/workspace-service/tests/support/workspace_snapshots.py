"""工作区快照测试共用:ensure/checkpoint、过期与清理辅助。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from database.session import session_scope
from fastapi.testclient import TestClient
from sqlalchemy import select
from workspace_service.models.sandbox import SandboxInstance
from workspace_service.models.snapshot import WorkspaceSnapshot
from workspace_service.services.workspace_snapshots import (
    purge_expired_snapshots,
    purge_orphan_snapshots,
)

from tests.conftest import ACCOUNT, FakeSandboxProvider


def _ensure(
    client: TestClient, scope_key: str, headers: dict[str, str] = ACCOUNT
) -> dict[str, Any]:
    response = client.post(
        "/v1/sandboxes:ensure",
        json={"kind": "generic", "scope_key": scope_key},
        headers=headers,
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def _checkpoint(client: TestClient, scope_key: str, **extra: Any) -> Any:
    return client.post(
        "/v1/workspace-snapshots:checkpoint",
        json={"scope_key": scope_key, **extra},
        headers=ACCOUNT,
    )


async def _expire(client: TestClient, sandbox_id: str) -> None:
    factory = client.app.state.session_factory
    async with session_scope(factory) as session:
        record = await session.get(SandboxInstance, sandbox_id)
        assert record is not None
        record.expires_at = datetime.now(UTC) - timedelta(seconds=5)


def _add_file(
    provider: FakeSandboxProvider,
    name: str,
    path: str,
    data: bytes,
    *,
    modified: float = 1.0,
) -> None:
    provider.add_entry(name, path, "file", size=len(data), modified=modified)
    provider.files.setdefault(name, {})[path] = data


async def _age_snapshot(client: TestClient, scope_key: str, *, days: int) -> None:
    factory = client.app.state.session_factory
    async with session_scope(factory) as session:
        record = await session.scalar(
            select(WorkspaceSnapshot).where(WorkspaceSnapshot.scope_key == scope_key)
        )
        assert record is not None
        record.updated_at = datetime.now(UTC) - timedelta(days=days)
        record.expires_at = datetime.now(UTC) - timedelta(days=1)


async def _purge_expired(
    client: TestClient,
    *,
    retention_days: int = 30,
    limit: int = 100,
    dry_run: bool = False,
) -> int:
    async with session_scope(client.app.state.session_factory) as session:
        return await purge_expired_snapshots(
            session,
            client.app.state.artifact_store,
            retention_days=retention_days,
            limit=limit,
            dry_run=dry_run,
        )


async def _purge_orphans(
    client: TestClient, *, limit: int = 100, dry_run: bool = False
) -> int:
    async with session_scope(client.app.state.session_factory) as session:
        return await purge_orphan_snapshots(
            session,
            client.app.state.artifact_store,
            limit=limit,
            dry_run=dry_run,
        )


def _object_files(tmp_path) -> list:
    root = tmp_path / "objects"
    return [path for path in root.rglob("*") if path.is_file()]
