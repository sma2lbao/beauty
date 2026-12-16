"""内部运维端点(不暴露在公网 /api/v1 契约里)。

MCP OAuth 回调已随 HTTP MCP 迁移到 connector-service;这里只保留按需挂载的
运维告警读取面(令牌口径与 `/internal/metrics` 一致)。
"""

from __future__ import annotations

from typing import Annotated, Any

from common.metrics import token_authorized
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from agent_orchestrator.api.deps import get_session, get_settings
from agent_orchestrator.core.config import Settings
from agent_orchestrator.services import alerts as alerts_service

router = APIRouter(prefix="/internal", tags=["internal"])

#: 运维告警读取面(见 docs/operations/alerting.md §4);不进 /api/v1 公共契约。
ALERTS_PATH = "/internal/alerts"

DBSession = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def install_alerts_endpoint(app: Any, settings: Settings) -> bool:
    """挂载 `GET /internal/alerts`;告警关闭时不注册(404,不暴露端点存在性)。

    令牌口径与 `/internal/metrics` 完全一致(共用 `token_authorized`):运维面
    不该有两套鉴权。读取的是 alerts 表的当前视图,firing 是待办、resolved 是回看。
    """
    if not settings.alerts_enabled:
        return False
    token = settings.metrics_token

    @app.get(ALERTS_PATH, include_in_schema=False)
    async def alerts_endpoint(
        request: Request,
        session: DBSession,
        _settings: SettingsDep,
    ) -> JSONResponse:
        if token and not token_authorized(request, token):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        return JSONResponse(await alerts_service.snapshot(session))

    return True
