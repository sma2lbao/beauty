"""博客 MCP provider：声明工具与权限，协议层由通用运行时负责。"""

from __future__ import annotations

from mcp_service.providers.base import ProviderContext
from mcp_service.runtime import ScopedMCPServer, ToolPolicy

from .client import BlogClient
from .resources import register_resources
from .tools_read import READ_SCOPE, register_read_tools
from .tools_write import register_write_tools

CALL_SCOPE = "mcp:tools:call"

INSTRUCTIONS = (
    "博客读写 MCP：读工具返回已发布且公开的内容，任意有效凭证可用；"
    "写/管理工具仅管理员账号可用。写前先读当前版本，"
    "create_post 响应里的 version 就是后续 update/publish 要带的 expected_version；"
    "版本冲突（409）时重新取版本再重试。详细流程见 guide 工具。"
)


class BlogProvider:
    slug = "blog"
    title = "博客 MCP"
    scopes = ("mcp:tools:read", "mcp:tools:call")

    def build(self, ctx: ProviderContext) -> ScopedMCPServer:
        server = ScopedMCPServer(
            name=self.slug,
            instructions=INSTRUCTIONS,
            token_verifier=ctx.token_verifier,
            issuer_url=ctx.issuer_url,
            resource_url=ctx.resource_url,
            tool_policies={},
            version="0.1.0",
        )
        blog = BlogClient(ctx.client, ctx.settings)
        read_policies = register_read_tools(server, blog)
        write_policies = register_write_tools(server, blog)
        register_resources(server, blog)
        server._tool_policies = {
            name: _policy(kind)
            for name, kind in {**read_policies, **write_policies}.items()
        }
        return server


def _policy(kind: str) -> ToolPolicy:
    if kind == "write":
        return ToolPolicy(scope=CALL_SCOPE, admin_only=True)
    if kind == "admin":
        return ToolPolicy(scope=READ_SCOPE, admin_only=True)
    return ToolPolicy(scope=READ_SCOPE)
