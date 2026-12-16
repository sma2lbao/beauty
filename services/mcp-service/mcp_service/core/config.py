"""MCP 接入服务配置(env 前缀 MCP_SERVICE__)。"""

from __future__ import annotations

from common.config import BaseAppSettings
from pydantic_settings import SettingsConfigDict


class Settings(BaseAppSettings):
    model_config = SettingsConfigDict(
        env_prefix="MCP_SERVICE__",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    service_name: str = "mcp-service"
    # 本服务在网关后面，用户鉴权由 MCP OAuth 资源服务完成，不启用通用 JWT 鉴权。
    auth_enabled: bool = False

    # account-service：API Key verify / OAuth introspect 与 OAuth issuer。
    account_base_url: str = "http://127.0.0.1:8001"
    account_internal_secret: str = ""
    account_issuer_url: str = "http://127.0.0.1:8001"

    # 第一个 provider（blog）调用的领域服务。
    blog_base_url: str = "http://127.0.0.1:8010"
    blog_internal_secret: str = ""

    # 每个 provider 的公网 resource 基地址：<base>/<provider slug>。
    public_mcp_base_url: str = "http://127.0.0.1:8007/api/mcp"
    # 单请求体上限：图片 Base64 上传需要覆盖 blog-service 的 5MB 图片上限。
    max_request_body_bytes: int = 8 * 1024 * 1024
