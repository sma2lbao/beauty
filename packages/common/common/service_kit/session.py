"""DB session 依赖:一请求一事务(事务边界只由 session_scope 负责)。

各服务原先各自写同一段 ``get_session``;这里收成单一真源。``database`` 在
函数内延迟导入——common 不在包级依赖 database(两者互为上下游会形成循环),
而本依赖只会在已装配 ``app.state.session_factory`` 的服务里执行。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

from fastapi import Request

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """按请求开启会话;退出时由 session_scope 提交/回滚。"""
    from database.session import session_scope

    factory = request.app.state.session_factory
    async with session_scope(factory) as session:
        yield session


__all__ = ["get_session"]
