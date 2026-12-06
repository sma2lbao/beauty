"""账号解析依赖(架构 §10):Bearer token 优先,X-Account-Id 仅作关闭鉴权时的临时头。

各服务此前逐字复制同一段 ``get_account_id``;这里收成单一真源,并保留三种
语义不同的变体(不要混用):

- ``get_account_id``:严格——没有凭据一律 401;
- ``get_optional_account_id``:凭据可选——无凭据返回 None(工具目录等公共读);
- ``get_viewer_account_id``:只在**关闭鉴权**时允许匿名,开启鉴权仍强制 Bearer
  (评测只读页这类"本地演示可匿名、生产必须登录"的端点);
- ``make_internal_account_dependency``:内部调用——只认 X-Account-Id,存在性
  由调用方的内部密钥依赖另行把关。

所有变体都会在解析成功后 ``bind_request_context``,让日志/审计带账号。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Header, Request

from common.auth import JwtVerifier, Principal
from common.errors import UnauthorizedError
from common.logging import bind_request_context
from common.security.internal_secret import ACCOUNT_HEADER

TOKEN_MISSING_MESSAGE = "缺少 Bearer token"
AUTH_DISABLED_ACCOUNT_MESSAGE = "缺少 X-Account-Id(鉴权未开启时的临时账号头)"
INTERNAL_ACCOUNT_MESSAGE = "内部调用缺少 X-Account-Id"


def _verifier(request: Request) -> JwtVerifier | None:
    """当前请求的 token 校验器;None = 该部署显式关闭了鉴权。"""
    return getattr(request.app.state, "token_verifier", None)


def _bearer_token(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise UnauthorizedError("auth.token_missing", TOKEN_MISSING_MESSAGE)
    return authorization.split(" ", 1)[1].strip()


async def resolve_principal(
    request: Request,
    *,
    x_account_id: str | None,
    authorization: str | None,
) -> Principal:
    """解析调用方主体:有校验器时只认 Bearer,无校验器时才认临时头。"""
    verifier = _verifier(request)
    if verifier is None:
        if not x_account_id:
            raise UnauthorizedError(
                "auth.account_missing", AUTH_DISABLED_ACCOUNT_MESSAGE
            )
        bind_request_context(account_id=x_account_id)
        # 无 token 场景没有用户身份;owner_subject 等按空 subject 处理
        return Principal(subject="", account_id=x_account_id, scopes=(), raw_claims={})
    principal = await verifier.verify(_bearer_token(authorization))
    bind_request_context(account_id=principal.account_id, user_id=principal.subject)
    return principal


async def get_principal(
    request: Request,
    x_account_id: Annotated[str | None, Header(alias=ACCOUNT_HEADER)] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> Principal:
    """严格解析:IdP token 优先,鉴权关闭时才认临时头。"""
    return await resolve_principal(
        request, x_account_id=x_account_id, authorization=authorization
    )


async def get_account_id(
    principal: Annotated[Principal, Depends(get_principal)],
) -> str:
    """严格账号依赖:无凭据 401。"""
    return principal.account_id


async def get_optional_account_id(
    request: Request,
    x_account_id: Annotated[str | None, Header(alias=ACCOUNT_HEADER)] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> str | None:
    """可选账号:无凭据返回 None;带了 Bearer 就严格校验(错 token 仍 401)。

    用于"匿名可看内置目录、登录后追加账号私有内容"的端点——不要在需要
    账号隔离的写路径上使用。
    """
    verifier = _verifier(request)
    if verifier is None:
        if not x_account_id:
            return None
        bind_request_context(account_id=x_account_id)
        return x_account_id
    if not authorization:
        return None
    principal = await verifier.verify(_bearer_token(authorization))
    bind_request_context(account_id=principal.account_id, user_id=principal.subject)
    return principal.account_id


async def get_viewer_account_id(
    request: Request,
    x_account_id: Annotated[str | None, Header(alias=ACCOUNT_HEADER)] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> str | None:
    """只读账号:关闭鉴权时允许匿名;开启鉴权时仍强制 Bearer。

    与 ``get_optional_account_id`` 的差别只在开启鉴权后是否接受匿名。
    """
    verifier = _verifier(request)
    if verifier is None:
        if not x_account_id:
            return None
        bind_request_context(account_id=x_account_id)
        return x_account_id
    principal = await verifier.verify(_bearer_token(authorization))
    bind_request_context(account_id=principal.account_id, user_id=principal.subject)
    return principal.account_id


def make_internal_account_dependency(
    *,
    error_message: str = INTERNAL_ACCOUNT_MESSAGE,
) -> Callable[..., Awaitable[str]]:
    """生成内部调用账号依赖:只认显式 X-Account-Id,缺失即 401。

    内部密钥校验是另一个关注点(``require_internal_secret``),由端点自行
    组合;本依赖只负责把账号头解析成账号并绑定日志上下文。
    """

    async def get_internal_account_id(
        x_account_id: Annotated[str | None, Header(alias=ACCOUNT_HEADER)] = None,
    ) -> str:
        if not x_account_id:
            raise UnauthorizedError("auth.account_missing", error_message)
        bind_request_context(account_id=x_account_id)
        return x_account_id

    return get_internal_account_id


get_internal_account_id = make_internal_account_dependency()

__all__ = [
    "AUTH_DISABLED_ACCOUNT_MESSAGE",
    "INTERNAL_ACCOUNT_MESSAGE",
    "TOKEN_MISSING_MESSAGE",
    "get_account_id",
    "get_internal_account_id",
    "get_optional_account_id",
    "get_principal",
    "get_viewer_account_id",
    "make_internal_account_dependency",
    "resolve_principal",
]
