"""工作区清单(GET /v1/sandboxes/{id}/manifest):忽略目录、截断与边界。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from common.errors import NotFoundError, UpstreamError
from database.session import session_scope
from fastapi.testclient import TestClient
from workspace_service.models.sandbox import SandboxInstance
from workspace_service.schemas.sandbox import (
    MAX_MANIFEST_DEPTH,
    MAX_MANIFEST_ENTRIES,
)

from tests.conftest import ACCOUNT, OTHER, FakeSandboxProvider


def _create(client: TestClient, **payload: Any) -> dict[str, Any]:
    response = client.post("/v1/sandboxes", json=payload, headers=ACCOUNT)
    assert response.status_code == 201, response.text
    return response.json()


def _manifest(
    client: TestClient,
    sandbox_id: str,
    *,
    headers: dict[str, str] | None = None,
    **params: Any,
) -> Any:
    return client.get(
        f"/v1/sandboxes/{sandbox_id}/manifest",
        params=params,
        headers=ACCOUNT if headers is None else headers,
    )


async def _set_expired(client: TestClient, sandbox_id: str) -> None:
    factory = client.app.state.session_factory
    async with session_scope(factory) as session:
        record = await session.get(SandboxInstance, sandbox_id)
        assert record is not None
        record.expires_at = datetime.now(UTC) - timedelta(seconds=5)


def test_manifest_lists_files_and_skips_ignored_dirs(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    sandbox = _create(client)
    name = sandbox["name"]
    sandbox_provider.add_entry(name, "/workspace/index.html", "file", size=10)
    sandbox_provider.add_entry(name, "/workspace/src", "dir")
    sandbox_provider.add_entry(name, "/workspace/src/app.js", "file", size=4)
    sandbox_provider.add_entry(name, "/workspace/node_modules", "dir")
    sandbox_provider.add_entry(
        name, "/workspace/node_modules/pkg/index.js", "file", size=99
    )

    response = _manifest(client, sandbox["id"])

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["path"] == "/workspace"
    assert body["truncated"] is False
    assert [entry["path"] for entry in body["entries"]] == [
        "/workspace/index.html",
        "/workspace/src",
        "/workspace/src/app.js",
    ]
    assert sandbox_provider.list_calls == [(name, "/workspace", MAX_MANIFEST_DEPTH)]


def test_manifest_truncates_beyond_max_entries(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    sandbox = _create(client)
    for index in range(MAX_MANIFEST_ENTRIES + 1):
        sandbox_provider.add_entry(
            sandbox["name"], f"/workspace/f{index:04d}.txt", "file", size=index
        )

    body = _manifest(client, sandbox["id"]).json()

    assert body["truncated"] is True
    assert len(body["entries"]) == MAX_MANIFEST_ENTRIES
    assert body["entries"][0]["path"] == "/workspace/f0000.txt"
    last = f"/workspace/f{MAX_MANIFEST_ENTRIES - 1:04d}.txt"
    assert body["entries"][-1]["path"] == last


def test_manifest_query_bounds(client: TestClient) -> None:
    sandbox = _create(client)
    assert _manifest(client, sandbox["id"], path="").status_code == 422
    assert _manifest(client, sandbox["id"], depth=0).status_code == 422
    assert (
        _manifest(client, sandbox["id"], depth=MAX_MANIFEST_DEPTH + 1).status_code
        == 422
    )
    assert _manifest(client, sandbox["id"], max_entries=0).status_code == 422
    assert (
        _manifest(
            client, sandbox["id"], max_entries=MAX_MANIFEST_ENTRIES + 1
        ).status_code
        == 422
    )


@pytest.mark.parametrize(
    "path", ["/etc/passwd", "/workspace/../etc/passwd", "workspace/a"]
)
def test_manifest_rejects_invalid_path(
    client: TestClient, sandbox_provider: FakeSandboxProvider, path: str
) -> None:
    sandbox = _create(client)

    response = _manifest(client, sandbox["id"], path=path)

    assert response.status_code == 400, response.text
    assert response.json()["code"] == "sandbox.path_invalid"
    assert sandbox_provider.list_calls == []


def test_manifest_is_account_isolated(client: TestClient) -> None:
    sandbox = _create(client)

    assert _manifest(client, sandbox["id"], headers=OTHER).status_code == 404
    assert _manifest(client, sandbox["id"]).status_code == 200


def test_manifest_provider_errors(client: TestClient, sandbox_provider) -> None:
    sandbox = _create(client)
    sandbox_provider.list_error = NotFoundError(
        "sandbox.file_not_found", "沙箱内目录不存在:/workspace/nope"
    )
    missing = _manifest(client, sandbox["id"], path="/workspace/nope")
    assert missing.status_code == 404
    assert missing.json()["code"] == "sandbox.file_not_found"

    sandbox_provider.list_error = UpstreamError(
        "sandbox.provider_unavailable", "沙箱运行时不可用"
    )
    unavailable = _manifest(client, sandbox["id"])
    assert unavailable.status_code == 502
    assert unavailable.json()["code"] == "sandbox.provider_unavailable"

    sandbox_provider.list_error = None
    sandbox_provider.fail_list = True
    failed = _manifest(client, sandbox["id"])
    assert failed.status_code == 502
    assert failed.json()["code"] == "sandbox.provider_error"


async def test_manifest_on_expired_sandbox_conflicts(
    client: TestClient, sandbox_provider: FakeSandboxProvider
) -> None:
    sandbox = _create(client)
    await _set_expired(client, sandbox["id"])

    response = _manifest(client, sandbox["id"])

    assert response.status_code == 409
    assert response.json()["code"] == "sandbox.expired"
    assert sandbox_provider.destroyed == [sandbox["name"]]
