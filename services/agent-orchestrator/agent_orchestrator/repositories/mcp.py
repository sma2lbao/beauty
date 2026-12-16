"""stdio MCP server 仓储。"""

from __future__ import annotations

from database.repository import AccountRepository

from agent_orchestrator.models.mcp import MCPServer


class MCPServerRepository(AccountRepository[MCPServer]):
    model = MCPServer
    not_found_code = "mcp.server_not_found"
    not_found_message = "MCP server 不存在"
    id_detail_key = "mcp_server_id"

    async def find_by_name(self, account_id: str, name: str) -> MCPServer | None:
        return await self.session.scalar(
            self.scoped(account_id, MCPServer.name == name)
        )
