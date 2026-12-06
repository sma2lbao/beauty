"""FastAPI 依赖:DB session、调用方主体与账号解析。

账号来源(架构 §10,实现收在 common.security):默认(鉴权开启)校验 Bearer
token 的 claim;显式关闭鉴权(AUTH_ENABLED=false)才沿用 X-Account-Id 临时头。
内部端点(tool-service 调目录/执行)另走 X-Internal-Secret,账号由
X-Account-Id 显式传递。
"""

from __future__ import annotations

from typing import Annotated

from common.auth import Principal
from common.security import get_account_id, get_internal_account_id, get_principal
from common.service_kit import get_session
from fastapi import Depends

__all__ = [
    "get_account_id",
    "get_internal_account_id",
    "get_owner_subject",
    "get_principal",
    "get_session",
]


async def get_owner_subject(
    principal: Annotated[Principal, Depends(get_principal)],
) -> str | None:
    """授权归属人:token 的 subject;无鉴权模式下为空。"""
    return principal.subject or None
