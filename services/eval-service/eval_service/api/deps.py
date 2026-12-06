"""FastAPI 依赖:DB session、账号解析与服务配置。

账号语义见 common.security:写路径严格(``get_account_id``),只读路径用
``get_viewer_account_id``(仅关闭鉴权时允许匿名)。
"""

from __future__ import annotations

from common.artifacts import ArtifactStore
from common.security import get_account_id, get_viewer_account_id
from common.service_kit import get_session
from fastapi import Request

from eval_service.core.config import Settings

__all__ = [
    "get_account_id",
    "get_artifact_store",
    "get_session",
    "get_settings",
    "get_viewer_account_id",
]


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_artifact_store(request: Request) -> ArtifactStore | None:
    """报告对象存储;database 模式为 None，报告保持内联。"""

    return request.app.state.artifact_store
