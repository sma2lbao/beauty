"""API v1 聚合路由。"""

from fastapi import APIRouter

from workspace_service.api.v1 import (
    artifacts,
    git_repos,
    objects,
    sandbox_audit,
    sandbox_sessions,
    sandbox_usage,
    sandboxes,
    workspace_snapshots,
    workspaces,
)

api_router = APIRouter()
api_router.include_router(workspaces.router)
api_router.include_router(artifacts.router)
api_router.include_router(git_repos.router)
api_router.include_router(objects.router)
api_router.include_router(sandboxes.router)
api_router.include_router(sandbox_sessions.router)
api_router.include_router(sandbox_audit.router)
api_router.include_router(sandbox_usage.router)
api_router.include_router(workspace_snapshots.router)
