"""服务配置(env 前缀 BLOG__,公共字段见 common.service_kit)。

blog-service 是**内部服务**:浏览器流量统一经 api-gateway 进入
(公开只读经 /api/blog/*,MCP 经 /api/mcp/blog),因此这里关闭 JWT 鉴权,
管理写路由改用 X-Internal-Secret + X-Account-Id 的服务间约定。
"""

from common.service_kit import ServiceSettings
from pydantic import Field, SecretStr
from pydantic_settings import SettingsConfigDict


class Settings(ServiceSettings):
    model_config = SettingsConfigDict(
        env_prefix="BLOG__",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    service_name: str = "blog-service"
    # 本地默认连 deploy/docker-compose.yml 的 postgres:16;测试走临时 SQLite
    database_url: str = "postgresql+asyncpg://beauty:beauty@localhost:5432/beauty_blog"
    # 鉴权在网关完成:本服务不校验用户 JWT,管理面只认内部密钥
    auth_enabled: bool = False
    # 服务间内部密钥(与 api-gateway 的 BLOG__INTERNAL_SECRET 一致);
    # 留空则管理面一律 401——fail closed,不会裸奔
    internal_secret: str = ""

    # 草稿预览:管理面签发的短时链接(签名 = HMAC-SHA256(preview_secret, slug+exp))。
    # 留空 = 预览功能关闭(fail closed),公开预览接口返回 503 blog.preview_disabled。
    preview_secret: str = ""
    preview_ttl_seconds: int = Field(default=86400, ge=60, le=30 * 86400)

    # 图片上传:默认落腾讯云 COS(与 workspace-service 同一套配置字段),
    # 公开读取经 api-gateway 的 /api/blog/media/* 转发。
    # 本地无 COS 凭据时在 .env 显式改 filesystem(见 .env.example)。
    artifact_store: str = "cos"
    artifact_root: str = "./.artifacts"
    # COS 后端(artifact_store=cos):字段与 workspace-service 保持一致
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
    # 单张图片上限(Base64 解码后);网关 MCP 请求体上限需大于它的编码长度
    media_max_bytes: int = Field(default=5 * 1024 * 1024, ge=1024)
    # 管理接口返回的图片绝对地址前缀(= 网关公开代理路径)
    public_media_base_url: str = "http://127.0.0.1:8007/api/blog/media"

    # RSS / sitemap 用的站点信息(与 apps/blog/blog.config.ts 保持一致)
    site_url: str = "https://blog.beautymoon.cn"
    site_title: str = "beauty moon · 学习笔记"
    site_description: str = (
        "TypeScript、Python 与 Agent 工程的学习记录:"
        "读书笔记、实验和可以跑起来的小项目。"
    )
    site_language: str = "zh-CN"

    # 发布后触发 Next 按 tag 失效;不配则只落 outbox 不投递(本地/测试)
    revalidate_url: str | None = None
    revalidate_secret: str = ""
    revalidate_timeout_seconds: float = 5.0

    # outbox:业务状态与事件同事务落库;dispatcher 只在配置了 revalidate_url 时启动
    outbox_enabled: bool = True
    outbox_dispatch_interval_seconds: float = Field(default=2.0, gt=0)
    outbox_batch_size: int = Field(default=50, ge=1)
    outbox_max_attempts: int = Field(default=5, ge=1)
