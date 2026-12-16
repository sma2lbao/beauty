"""博客 MCP 资源：指南与已发布文章正文。"""

from __future__ import annotations

from mcp.server.mcpserver.exceptions import ResourceError

from mcp_service.auth import current_principal
from mcp_service.runtime import ScopedMCPServer

from .client import BlogClient, ToolFailure
from .guide import BLOG_MCP_GUIDE


def register_resources(server: ScopedMCPServer, blog: BlogClient) -> None:
    def require_read() -> None:
        if "mcp:tools:read" not in current_principal().scopes:
            raise ResourceError("权限不足：读取资源需要 mcp:tools:read")

    @server.resource(
        "blog://guide",
        name="guide",
        description="博客 MCP 操作指引",
        mime_type="text/markdown",
    )
    async def guide_resource() -> str:
        require_read()
        return BLOG_MCP_GUIDE

    @server.resource(
        "blog://posts/{slug}",
        name="post",
        description="已发布文章的 Markdown 正文",
        mime_type="text/markdown",
    )
    async def post_resource(slug: str) -> str:
        require_read()
        try:
            post = await blog.public_get("posts/" + slug)
        except ToolFailure as exc:
            raise ResourceError(str(exc)) from exc
        return str(post.get("content") or "")
