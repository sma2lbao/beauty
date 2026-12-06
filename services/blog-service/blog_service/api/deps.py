"""FastAPI 依赖:DB session、配置、内部调用鉴权与操作者身份。"""

from __future__ import annotations

from typing import Annotated

from common.artifacts import ArtifactStore
from common.security import (
    make_internal_account_dependency,
    make_internal_secret_dependency,
)
from common.service_kit import get_session
from fastapi import Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from blog_service.core.config import Settings

require_internal_secret = make_internal_secret_dependency(
    error_code="blog.admin_forbidden",
    error_message="管理接口未开放(缺少或错误的内部密钥)",
)
# 本服务不校验用户 JWT:账号由 api-gateway 认证后经 X-Account-Id 透传,
# 缺失即 401(内部密钥另由 require_internal_secret 把关)。
get_account_id = make_internal_account_dependency(
    error_message="缺少 X-Account-Id(内部调用必须透传账号)"
)


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_artifact_store(request: Request) -> ArtifactStore | None:
    """图片对象存储;未装配(理论上不会发生)时由媒体服务返回明确错误。"""
    return getattr(request.app.state, "artifact_store", None)


async def get_api_key_id(
    x_api_key_id: Annotated[str | None, Header(alias="X-Api-Key-Id")] = None,
) -> str | None:
    return x_api_key_id or None


InternalAuth = Annotated[None, Depends(require_internal_secret)]
DBSession = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
AccountId = Annotated[str, Depends(get_account_id)]
ApiKeyId = Annotated[str | None, Depends(get_api_key_id)]
StoreDep = Annotated[ArtifactStore | None, Depends(get_artifact_store)]
