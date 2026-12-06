"""交付物存储装配:配置字段与装配逻辑见 common.artifact_settings。

保留本模块作为服务内稳定入口(测试与 main 都从这里导入)。
"""

from __future__ import annotations

from common.artifacts import ArtifactStore

from workspace_service.core.config import Settings


def build_store(settings: Settings) -> ArtifactStore | None:
    """按 settings.artifact_store 构造存储;未知后端/COS 缺配置启动即失败。"""
    return settings.build_store()
