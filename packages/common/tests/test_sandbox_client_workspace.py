"""common.clients.sandbox 工作区清单/快照 checkpoint(零网络 MockTransport)。"""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest
from common.clients.sandbox import SandboxClient
from common.errors import UpstreamError

BASE_URL = "http://sandbox.local"


def _client(
    handler: Callable[[httpx.Request], httpx.Response],
    tokens: list[str],
    timeout_seconds: float = 60.0,
) -> SandboxClient:
    async def token_provider(account_id: str) -> str:
        tokens.append(account_id)
        return f"tok-{account_id}"

    return SandboxClient(
        BASE_URL,
        timeout_seconds,
        transport=httpx.MockTransport(handler),
        token_provider=token_provider,
    )


async def test_manifest_hits_expected_path_and_parses_entries() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "path": "/workspace",
                "entries": [
                    {
                        "path": "/workspace/index.html",
                        "name": "index.html",
                        "kind": "file",
                        "size_bytes": 42,
                        "modified": 1700000000.5,
                    },
                    {
                        "path": "/workspace/src",
                        "name": "src",
                        "kind": "dir",
                        "size_bytes": None,
                        "modified": None,
                    },
                ],
                "truncated": False,
            },
        )

    client = _client(handler, [])
    manifest = await client.manifest(
        "t-a", "sb-1", path="/workspace/app", depth=6, max_entries=100
    )

    request = seen[0]
    assert request.method == "GET"
    assert request.url.path == "/v1/sandboxes/sb-1/manifest"
    assert request.url.params["path"] == "/workspace/app"
    assert request.url.params["depth"] == "6"
    assert request.url.params["max_entries"] == "100"
    assert request.headers["Authorization"] == "Bearer tok-t-a"
    assert manifest.path == "/workspace"
    assert manifest.truncated is False
    assert [entry.path for entry in manifest.entries] == [
        "/workspace/index.html",
        "/workspace/src",
    ]
    assert manifest.entries[0].kind == "file"
    assert manifest.entries[0].size_bytes == 42
    assert manifest.entries[0].modified == 1700000000.5
    assert manifest.entries[1].kind == "dir"
    await client.aclose()


async def test_manifest_rejects_malformed_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"path": "/workspace", "entries": "bad"})

    client = _client(handler, [])
    with pytest.raises(UpstreamError) as excinfo:
        await client.manifest("t-a", "sb-1")
    assert excinfo.value.code == "sandbox.upstream_error"
    await client.aclose()


async def test_checkpoint_posts_scope_key_and_run_id() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "id": "snap-1",
                "scope_key": "conversation:c1",
                "version": 2,
                "mode": "archive",
                "storage": "filesystem",
                "size_bytes": 10,
                "sha256": "a" * 64,
                "entry_count": 1,
                "truncated": False,
                "manifest": [],
                "repos": [],
                "warnings": [],
            },
        )

    client = _client(handler, [])
    result = await client.checkpoint(
        "t-a",
        scope_key="conversation:c1",
        run_id="r-1",
        workspace_id="ws-1",
    )
    assert result["id"] == "snap-1"
    request = seen[0]
    assert request.method == "POST"
    assert request.url.path == "/v1/workspace-snapshots:checkpoint"
    assert json.loads(request.content) == {
        "scope_key": "conversation:c1",
        "run_id": "r-1",
        "workspace_id": "ws-1",
    }
    await client.aclose()
