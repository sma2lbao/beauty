"""FastAPI 依赖:DB session、账号解析(§10)、配置与交付物存储。"""

from __future__ import annotations

from common.artifacts import ArtifactStore
from common.errors import UpstreamError
from common.security import get_account_id
from common.service_kit import get_session
from fastapi import Request

from workspace_service.core.config import Settings
from workspace_service.services.git_lease import GitLeaseClient
from workspace_service.services.sandbox_provider import SandboxProvider
from workspace_service.services.shell_sessions import ShellSessionManager

__all__ = [
    "get_account_id",
    "get_artifact_store",
    "get_git_lease_client",
    "get_sandbox_provider",
    "get_session",
    "get_settings",
    "get_shell_sessions",
]


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_artifact_store(request: Request) -> ArtifactStore | None:
    """lifespan 按配置装配的存储;database 模式为 None(内容随行)。"""
    return request.app.state.artifact_store


def get_sandbox_provider(request: Request) -> SandboxProvider:
    """lifespan 装配的沙箱 provider(测试注入优先)。"""
    provider: SandboxProvider | None = getattr(
        request.app.state, "sandbox_provider", None
    )
    if provider is None:
        raise UpstreamError("sandbox.provider_unavailable", "沙箱 provider 尚未装配")
    return provider


def get_shell_sessions(request: Request) -> ShellSessionManager:
    """lifespan 装配的进程内 shell 会话管理器(每个进程一个实例)。"""
    manager: ShellSessionManager | None = getattr(
        request.app.state, "shell_sessions", None
    )
    if manager is None:
        raise UpstreamError("sandbox.provider_unavailable", "shell 会话管理器尚未装配")
    return manager


def get_git_lease_client(request: Request) -> GitLeaseClient | None:
    """lifespan 装配的 connector Git 租约客户端(测试可注入替身)。"""
    return getattr(request.app.state, "git_lease_client", None)
