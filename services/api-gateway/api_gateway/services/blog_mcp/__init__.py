"""公开博客 MCP Server:协议、鉴权、工具与资源的统一入口。"""

from .client import BlogClient, authenticate
from .guide import BLOG_MCP_GUIDE
from .protocol import (
    MAX_PAYLOAD_BYTES,
    PROTOCOL_VERSION_LEGACY,
    PROTOCOL_VERSION_STATELESS,
    SUPPORTED_PROTOCOL_VERSIONS,
    MCPPrincipal,
    ToolFailure,
    ToolText,
    discover_result,
)
from .resources import list_resources, read_resource
from .server import handle_jsonrpc
from .tools import ADMIN_TOOLS, HANDLERS, WRITE_TOOLS, call_tool

__all__ = [
    "ADMIN_TOOLS",
    "BLOG_MCP_GUIDE",
    "BlogClient",
    "HANDLERS",
    "MAX_PAYLOAD_BYTES",
    "MCPPrincipal",
    "PROTOCOL_VERSION_LEGACY",
    "PROTOCOL_VERSION_STATELESS",
    "SUPPORTED_PROTOCOL_VERSIONS",
    "ToolFailure",
    "ToolText",
    "WRITE_TOOLS",
    "authenticate",
    "call_tool",
    "discover_result",
    "handle_jsonrpc",
    "list_resources",
    "read_resource",
]
