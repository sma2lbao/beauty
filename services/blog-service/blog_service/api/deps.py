"""FastAPI 依赖:DB session、配置、内部调用鉴权与操作者身份。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

from common.artifacts import ArtifactStore
from common.security import make_internal_secret_dependency
from database.session import session_scope
from fastapi import Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from blog_service.core.config import Settings

require_internal_secret = make_internal_secret_dependency(
    error_code="blog.admin_forbidden",
    error_message="管理接口未开放(缺少或错误的内部密钥)",
)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    factory = request.app.state.session_factory
    async with session_scope(factory) as session:
        yield session


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_artifact_store(request: Request) -> ArtifactStore | None:
    """图片对象存储;未装配(理论上不会发生)时由媒体服务返回明确错误。"""
    return getattr(request.app.state, "artifact_store", None)


async def get_account_id(
    x_account_id: Annotated[str | None, Header(alias="X-Account-Id")] = None,
) -> str:
    """操作者账号:由 api-gateway 校验用户身份后透传;缺失直接 401。

    本服务 BLOG__AUTH_ENABLED=false,不直连 IdP——网关已经做过认证,
    这里只认它注入的账号头(内部密钥另由 require_internal_secret 把关)。
    """
    if not x_account_id:
        raise _missing_account()
    return x_account_id


def _missing_account():
    from common.errors import UnauthorizedError

    return UnauthorizedError(
        "auth.account_missing", "缺少 X-Account-Id(内部调用必须透传账号)"
    )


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
