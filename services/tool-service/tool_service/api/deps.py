"""FastAPI 依赖:DB session、账号解析、配置与执行器。

账号来源与其余服务一致(common.security):默认(鉴权开启)校验 Bearer
token 的 claim;显式关闭鉴权才沿用 X-Account-Id 临时头。
"""

from __future__ import annotations

from common.security import get_account_id, get_optional_account_id
from common.service_kit import get_session
from fastapi import Request

from tool_service.core.config import Settings
from tool_service.services.connectors import ConnectorGateway
from tool_service.services.execution import ToolRunner
from tool_service.services.sandbox import SandboxProvider

__all__ = [
    "get_account_id",
    "get_connector_gateway",
    "get_optional_account_id",
    "get_sandbox_provider",
    "get_session",
    "get_settings",
    "get_tool_runner",
]


def get_settings(request: Request) -> Settings:
    """服务配置(启动时写进 app.state)。"""

    return request.app.state.settings


def get_tool_runner(request: Request) -> ToolRunner:
    """工具执行器(启动时装配,account 无关、可并发复用)。"""

    return request.app.state.tool_runner


def get_sandbox_provider(request: Request) -> SandboxProvider:
    """沙箱提供方(测试可能替换成假实现)。"""

    return request.app.state.sandbox_provider


def get_connector_gateway(request: Request) -> ConnectorGateway | None:
    """连接器网关(未配置内部密钥时为 None,目录只含内置工具)。"""

    return getattr(request.app.state, "connector_gateway", None)
