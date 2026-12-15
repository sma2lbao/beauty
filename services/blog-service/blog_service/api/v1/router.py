"""v1 路由汇总:公开只读 + 管理写。"""

from fastapi import APIRouter

from blog_service.api.v1.admin import router as admin_router
from blog_service.api.v1.private import router as private_router
from blog_service.api.v1.public import router as public_router

api_router = APIRouter()
api_router.include_router(public_router)
api_router.include_router(private_router)
api_router.include_router(admin_router)
