"""交付物/对象存储的配置 mixin(workspace / blog / eval 共用)。

三个服务此前各抄一份 `artifact_store` + 11 个 `artifact_cos_*` 字段与
`build_store`,字段含义与默认值已多次漂移。这里作为单一真源:

- 服务 Settings 只继承本 mixin,并覆盖 `artifact_store` 默认值(若不同);
- 装配方法保持懒导入:COS SDK 只在 `artifact_store=cos` 时加载。

本模块依赖 pydantic(common 已是 pydantic-settings 基座),但 `common.artifacts`
本身仍不依赖 pydantic,便于非 Settings 场景复用。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, SecretStr

from common.artifacts import COS_BACKEND, ArtifactStore, build_artifact_store

if TYPE_CHECKING:
    from common.cos_artifacts import CosArtifactConfig


class ArtifactStoreSettings(BaseModel):
    """对象存储配置与装配(所有字段走服务 env 前缀)。"""

    # 存储后端:database = 内容随行存 DB;filesystem = 本地目录;cos = 腾讯云 COS
    artifact_store: str = "filesystem"
    artifact_root: str = "./.artifacts"
    # COS 后端:桶名形如 <bucket>-<APPID>,地域如 ap-seoul;
    # endpoint 留空走默认域名,内网/加速域名才显式填 host(不带协议/路径)
    artifact_cos_bucket: str = ""
    artifact_cos_region: str = ""
    artifact_cos_secret_id: SecretStr | None = None
    artifact_cos_secret_key: SecretStr | None = None
    artifact_cos_token: SecretStr | None = None
    artifact_cos_scheme: str = "https"
    artifact_cos_endpoint: str = ""
    artifact_cos_timeout_seconds: float = 30.0
    artifact_cos_retry_times: int = 3
    artifact_cos_pool_max_size: int = 10

    def cos_config(self) -> CosArtifactConfig:
        """把配置映射成 COS 客户端参数;延迟导入,非 COS 后端不加载 SDK。"""
        from common.cos_artifacts import CosArtifactConfig

        return CosArtifactConfig(
            bucket=self.artifact_cos_bucket,
            region=self.artifact_cos_region,
            secret_id=_secret_value(self.artifact_cos_secret_id),
            secret_key=_secret_value(self.artifact_cos_secret_key),
            token=_secret_value(self.artifact_cos_token),
            scheme=self.artifact_cos_scheme,
            endpoint=self.artifact_cos_endpoint,
            timeout_seconds=self.artifact_cos_timeout_seconds,
            retry_times=self.artifact_cos_retry_times,
            pool_max_size=self.artifact_cos_pool_max_size,
        )

    def build_store(self) -> ArtifactStore | None:
        """按 artifact_store 构造存储;未知后端/COS 缺配置启动即失败。"""
        cos = self.cos_config() if self.artifact_store == COS_BACKEND else None
        return build_artifact_store(
            self.artifact_store,
            root=self.artifact_root,
            cos=cos,
        )

    def build_cos_client(self) -> Any:
        """构造桶级操作用的 COS 客户端;调用方只在 artifact_store=cos 时使用。"""
        from common.cos_artifacts import build_cos_client as _build

        return _build(self.cos_config())


def _secret_value(value: SecretStr | None) -> str:
    return value.get_secret_value() if value is not None else ""
