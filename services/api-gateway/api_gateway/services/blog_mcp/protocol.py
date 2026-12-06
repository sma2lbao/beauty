"""博客 MCP 的协议常量、principal 与工具级错误类型。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from common.errors import AppError, PermissionDeniedError

from api_gateway.services.blog_mcp_catalog import SLUG_PATTERN

#: 有状态会话栈(不带版本头的老客户端也落这里)
PROTOCOL_VERSION_LEGACY = "2025-03-26"
#: 无状态自包含栈(每请求自带版本头,不建会话)
PROTOCOL_VERSION_STATELESS = "2026-07-28"
#: 公告顺序:最新在前(server/discover 与错误响应共用)
SUPPORTED_PROTOCOL_VERSIONS = (PROTOCOL_VERSION_STATELESS, PROTOCOL_VERSION_LEGACY)

SERVER_INFO: dict[str, str] = {"name": "blog", "version": "0.1.0"}
SERVER_CAPABILITIES: dict[str, Any] = {"tools": {}, "resources": {}}
SERVER_INSTRUCTIONS = (
    "博客读写 MCP:读工具返回已发布文章,任意有效凭证可用;写/管理工具仅管理员账号可用。"
    "流程:先 list_taxonomy/list_posts 摸清内容,再 get_post 读正文;"
    "create_post 响应里的 version 就是后续 update/publish 要带的 expected_version,"
    "版本冲突(409)时重新取版本再重试;publish/unpublish/archive 对同一状态是 no-op,"
    "delete/restore 需匹配当前状态。专题用 create_topic/update_topic 管理,"
    "章节通过 create_post 的 topic/topic_order 归属专题。"
    "完整操作指引见工具 mcp__blog__guide。"
)


READ_SCOPE = "mcp:tools:read"
CALL_SCOPE = "mcp:tools:call"
RESOURCE_SCOPE = "artifacts:read"
RESOURCE_PREFIX = "blog://posts/"
#: 单请求体上限:正文很小,但图片走 Base64(约 +33%)会到数 MB;
#: 8MB 覆盖 blog-service 默认 5MB 图片上限,同时挡住误传大文件。
MAX_PAYLOAD_BYTES = 8 * 1024 * 1024

_SLUG_PATTERN = re.compile(SLUG_PATTERN)


class MCPMethodNotFoundError(AppError):
    """本部署不支持的 MCP 方法:JSON-RPC -32601。"""

    def __init__(self, method: str) -> None:
        super().__init__("mcp.method_not_found", f"本部署不支持该方法:{method}")
        self.rpc_code = -32601


class ToolFailure(Exception):
    """工具级失败:转成 tools/call 的 isError 结果,不升级为协议错误。"""


@dataclass(frozen=True)
class ToolText:
    """工具直接返回 Markdown 文本(不经 JSON 序列化,如操作指引)。"""

    text: str


#: account-service 返回的有效角色;未知/缺失一律按普通用户处理(fail closed)
ADMIN_ROLE = "admin"


@dataclass(frozen=True)
class MCPPrincipal:
    account_id: str
    api_key_id: str
    scopes: frozenset[str]
    role: str = "user"

    @property
    def is_admin(self) -> bool:
        return self.role == ADMIN_ROLE


def discover_result() -> dict[str, Any]:
    """server/discover 结果(无状态栈握手探测入口,仅需已认证)。"""
    return {
        "protocolVersions": list(SUPPORTED_PROTOCOL_VERSIONS),
        "protocolVersion": PROTOCOL_VERSION_STATELESS,
        "serverInfo": dict(SERVER_INFO),
        "capabilities": dict(SERVER_CAPABILITIES),
        "instructions": SERVER_INSTRUCTIONS,
    }


def _require_scope(principal: MCPPrincipal, scope: str) -> None:
    if scope not in principal.scopes:
        raise PermissionDeniedError("mcp.forbidden", f"缺少 scope:{scope}")
