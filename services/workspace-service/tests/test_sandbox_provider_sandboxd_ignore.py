"""SandboxdProvider 工作区清单忽略目录。"""

from __future__ import annotations

import httpx
from workspace_service.services.sandbox_provider import SandboxdProvider

from tests.support.sandbox_provider_sandboxd import SandboxdStub, _spec


def _provider(stub: SandboxdStub) -> SandboxdProvider:
    return SandboxdProvider(
        base_url="http://sandboxd.test:8088",
        token="sandboxd-test-token",
        default_image="python:3.11-slim",
        request_timeout_seconds=5.0,
        transport=httpx.MockTransport(stub.handler),
    )


async def test_list_dir_skips_ignored_directories() -> None:
    stub = SandboxdStub()
    stub.file_lists = {
        "/workspace": {
            "entries": [
                {"path": "/workspace/a.txt", "type": "file", "size": 1},
                {"path": "/workspace/.git", "type": "directory"},
            ]
        },
        "/workspace/.git": {
            "entries": [{"path": "/workspace/.git/config", "type": "file"}]
        },
    }
    provider = _provider(stub)
    await provider.create(_spec())

    entries = await provider.list_dir(
        "bm-abc", "/workspace", depth=4, ignore_dirs=frozenset({".git"})
    )

    assert [entry.path for entry in entries] == ["/workspace/a.txt"]
