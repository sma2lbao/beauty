"""v1 路由汇总。"""

from __future__ import annotations

from fastapi import APIRouter

from connector_service.api.v1 import connections, connectors, mcp, mcp_runtime

api_router = APIRouter()
api_router.include_router(connectors.router)
api_router.include_router(connections.router)
api_router.include_router(mcp.router)
api_router.include_router(mcp.internal_router)
api_router.include_router(mcp_runtime.router)

__all__ = ["api_router"]
