"""报告对象存储装配:配置字段与装配逻辑见 common.artifact_settings。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from common.artifacts import ArtifactStore

from eval_service.core.config import Settings

if TYPE_CHECKING:
    from common.cos_artifacts import CosArtifactConfig


def build_store(settings: Settings) -> ArtifactStore | None:
    """按 settings.artifact_store 构造存储;未知后端/COS 缺配置启动即失败。"""
    return settings.build_store()


def build_cos_config(settings: Settings) -> CosArtifactConfig:
    """把 Settings 映射成 COS 配置;延迟导入，非 COS 后端不加载 SDK。"""
    return settings.cos_config()


def build_cos_client(settings: Settings) -> Any:
    """构造桶级操作用的 COS 客户端;调用方只在 artifact_store=cos 时使用。"""
    return settings.build_cos_client()
