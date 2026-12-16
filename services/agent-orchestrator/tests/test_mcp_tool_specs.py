"""stdio MCP 工具规格:命名空间、白名单、免确认与工具缓存 TTL。"""

from __future__ import annotations

from agent_orchestrator.models.mcp import MCPServer
from agent_orchestrator.services import mcp as mcp_service

from tests.support.mcp_stdio import FakePool, _patch_repo, _stdio_model


def test_tool_specs_namespace_and_handler(monkeypatch) -> None:
    import asyncio

    server = _stdio_model()
    server.tools_allowlist = ["echo"]
    server.tools_cache = [
        {"name": "echo", "description": "回显", "inputSchema": {}},
        {"name": "blocked", "description": "不在白名单", "inputSchema": {}},
    ]
    _patch_repo(monkeypatch, server)
    pool = FakePool()

    async def scenario() -> None:
        specs = await mcp_service.tool_specs(  # type: ignore[arg-type]
            None, "t-1", secret="x", pool=pool
        )
        assert [spec.name for spec in specs] == ["mcp__fs_mcp__echo"]
        assert specs[0].requires_confirmation is True
        assert await specs[0].handler({"text": "hi"}) == "echo:hi"

        # auto_approve=True 的 server:工具免确认(对话路径才可能执行)
        server.auto_approve = True
        trusted = await mcp_service.tool_specs(  # type: ignore[arg-type]
            None, "t-1", secret="x", pool=pool
        )
        assert [spec.requires_confirmation for spec in trusted] == [False]

    asyncio.run(scenario())


def test_tools_cache_stale_only_when_over_ttl() -> None:
    """缓存过期只按时间戳与 TTL 判定:没工具/没测过都不算过期,朴素时间按 UTC。"""
    from datetime import UTC, datetime, timedelta

    now = datetime(2026, 11, 16, 12, tzinfo=UTC)
    base: dict = {
        "account_id": "t",
        "name": "Demo Server",
        "url": "",
        "transport": "stdio",
        "command": "uvx",
        "enabled": True,
        "tools_cache": [{"name": "echo"}],
    }

    def server(**overrides) -> MCPServer:
        return MCPServer(**{**base, **overrides})

    assert mcp_service._tools_cache_stale(server(), now) is False
    assert (
        mcp_service._tools_cache_stale(
            server(last_checked_at=now - timedelta(days=6)), now
        )
        is False
    )
    assert (
        mcp_service._tools_cache_stale(
            server(last_checked_at=now - timedelta(days=8)), now
        )
        is True
    )
    assert (
        mcp_service._tools_cache_stale(
            server(last_checked_at=(now - timedelta(days=8)).replace(tzinfo=None)), now
        )
        is True
    )
    assert (
        mcp_service._tools_cache_stale(
            server(tools_cache=[], last_checked_at=now - timedelta(days=30)), now
        )
        is False
    )
