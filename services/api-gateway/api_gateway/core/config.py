"""API 网关配置(env 前缀 API_GATEWAY__,约定见 common.config)。"""

from common.config import BaseAppSettings
from pydantic_settings import SettingsConfigDict


class Settings(BaseAppSettings):
    model_config = SettingsConfigDict(
        env_prefix="API_GATEWAY__",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    service_name: str = "api-gateway"
    # 本地跨端口调试用;生产 SPA 与 API 网关同源,不需要 CORS
    app_origin: str = "http://localhost:5173"
    # M0-06 代理目标
    runtime_base_url: str = "http://127.0.0.1:8002"
    account_base_url: str = "http://127.0.0.1:8001"
    workspace_base_url: str = "http://127.0.0.1:8005"
    knowledge_base_url: str = "http://127.0.0.1:8006"
    connector_base_url: str = "http://127.0.0.1:8004"
    llm_gateway_base_url: str = "http://127.0.0.1:8003"
    eval_base_url: str = "http://127.0.0.1:8009"
    # 博客服务(apps/blog 的 SSR 数据源;公开只读经 /api/blog/* 转发)
    blog_base_url: str = "http://127.0.0.1:8010"
    # 通用 MCP 接入服务：/api/mcp/{provider} 与 OAuth protected resource metadata
    mcp_service_base_url: str = "http://127.0.0.1:8011"
    # 浏览器直连 SSE 的公开 runtime 地址(M0-06 stream token)
    runtime_public_url: str = "http://127.0.0.1:8002"
    # M0-05 Cookie 会话:值必须用环境变量覆盖;默认仅供本地
    session_secret: str = "dev-api-gateway-session-secret-change-me"
    cookie_secure: bool = False
    cookie_name: str = "bm_session"
    csrf_cookie_name: str = "bm_csrf"
    cookie_ttl_seconds: int = 7 * 24 * 3600
    # 内部签发(stream token)使用的共享密钥;为空则 /api/stream-token 503
    internal_secret: str = ""
    # 每账号/IP 每分钟请求数;配置 REDIS_URL 后走 Redis 固定窗口(多副本共享
    # 计数),未配置回退进程内滑动窗口(单副本,见 docs/operations/rate-limiting.md)
    rate_limit_per_minute: int = 120
    # 博客公开只读接口的独立限流桶:SSR/ISR 每次构建会批量取数
    blog_rate_limit_per_minute: int = 600
    # 网关调 blog-service 私有读 API 的内部密钥(对应 BLOG__INTERNAL_SECRET);
    # MCP 写工具的内部密钥在 mcp-service 配置
    blog_internal_secret: str = ""
    # 写/管理授权按账号有效角色判定(account-service 返回 role),网关不维护名单
    redis_url: str | None = None
    # /readyz 可选上游探测:默认关闭,避免上游抖动把 API 网关级联打成不就绪(R-37)
    ready_probe_upstreams: bool = False
