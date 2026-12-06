"""FastAPI 依赖:DB session、账号解析(§10)、嵌入提供方与配置。"""

from __future__ import annotations

from common.security import get_account_id
from common.service_kit import get_session
from fastapi import Request

from knowledge_service.core.config import Settings
from knowledge_service.services.embeddings import EmbeddingProvider
from knowledge_service.services.rerank import Reranker

__all__ = [
    "get_account_id",
    "get_embedder",
    "get_reranker",
    "get_session",
    "get_settings",
]


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_embedder(request: Request) -> EmbeddingProvider:
    return request.app.state.embedder


def get_reranker(request: Request) -> Reranker | None:
    """重排提供方;未启用时为 None(检索走 RRF 顺序)。"""
    return request.app.state.reranker
