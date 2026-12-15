"""tool-service 入口:service-kit 装配 + 沙箱/知识库/fetch 运行时生命周期。"""

from __future__ import annotations

from common.auth import JwtVerifier
from common.service_kit import build_lifespan, create_service_app, install_database
from fastapi import FastAPI

from tool_service.api.health import health_router
from tool_service.api.v1.router import api_router
from tool_service.core.config import Settings
from tool_service.services.connectors import ConnectorGateway
from tool_service.services.execution import ToolRunner
from tool_service.services.execution.arguments import is_available
from tool_service.services.executors.fetch import FetchClient
from tool_service.services.executors.fetch_cache import build_fetch_cache
from tool_service.services.executors.fetch_credentials import (
    ConnectorCredentialClient,
    CredentialResolver,
)
from tool_service.services.executors.fetch_prompt import (
    GatewayPromptExtractor,
    PromptExtractor,
)
from tool_service.services.executors.http import HttpToolExecutor, KnowledgeRuntime
from tool_service.services.executors.web_search import SearchClient
from tool_service.services.sandbox import SandboxProvider, SandboxRuntime


def build_fetch_client(settings: Settings) -> FetchClient | None:
    """按配置构造抓取客户端;未开启 fetch 时返回 None(目录也不暴露该工具)。"""

    if not settings.fetch_enabled:
        return None
    allowed_hosts = tuple(
        host for host in settings.fetch_allowed_hosts.split(",") if host.strip()
    )
    cache = build_fetch_cache(
        redis_url=settings.redis_url,
        ttl_seconds=settings.fetch_cache_ttl_seconds,
        max_entries=settings.fetch_cache_max_entries,
    )
    credentials: CredentialResolver | None = None
    if (
        settings.fetch_connector_credentials_enabled
        and settings.connector_internal_secret
    ):
        credentials = ConnectorCredentialClient(
            base_url=settings.connector_base_url,
            internal_secret=settings.connector_internal_secret,
            timeout_seconds=settings.fetch_connector_timeout_seconds,
        )
    return FetchClient(
        timeout_seconds=settings.fetch_timeout_seconds,
        max_bytes=settings.fetch_max_bytes,
        max_redirects=settings.fetch_max_redirects,
        allowed_hosts=allowed_hosts,
        extract=settings.fetch_extract_enabled,
        cache=cache,
        cache_ttl_seconds=settings.fetch_cache_ttl_seconds,
        respect_robots=settings.fetch_robots_enabled,
        per_host_min_interval_seconds=settings.fetch_per_host_min_interval_seconds,
        credentials=credentials,
    )


def build_fetch_prompter(settings: Settings) -> PromptExtractor | None:
    """按配置构造 prompt 抽取器;关闭或未配网关地址时返回 None。"""

    if not settings.fetch_prompt_enabled or not settings.llm_gateway_url:
        return None
    return GatewayPromptExtractor(
        base_url=settings.llm_gateway_url,
        internal_secret=settings.internal_secret,
        model=settings.fetch_prompt_model,
        timeout_seconds=settings.fetch_prompt_timeout_seconds,
    )


def build_search_client(settings: Settings) -> SearchClient | None:
    """按配置构造搜索客户端;未开启/未配密钥时返回 None(目录也不暴露)。"""

    if not is_available("web_search", settings):
        return None
    return SearchClient(
        provider=settings.search_provider,
        api_key=settings.search_api_key,
        base_url=settings.search_base_url,
        timeout_seconds=settings.search_timeout_seconds,
        max_bytes=settings.search_max_bytes,
        default_results=settings.search_default_results,
        max_results=settings.search_max_results,
    )


def create_app(
    settings: Settings | None = None,
    token_verifier: JwtVerifier | None = None,
    *,
    sandbox_provider: SandboxProvider | None = None,
    http_executor: HttpToolExecutor | None = None,
    fetch_client: FetchClient | None = None,
    search_client: SearchClient | None = None,
    connector_gateway: ConnectorGateway | None = None,
) -> FastAPI:
    """构造应用;测试可注入 token_verifier、假沙箱提供方与假 HTTP 执行器。"""

    resolved = settings or Settings()

    async def startup(app: FastAPI) -> None:
        await install_database(app)
        runtime: SandboxRuntime | None = None
        provider: SandboxProvider | None = sandbox_provider
        if provider is None:
            runtime = SandboxRuntime(settings=resolved)
            provider = runtime.provider
        knowledge_runtime: KnowledgeRuntime | None = None
        prompt_extractor: PromptExtractor | None = None
        executor = http_executor
        fetcher = fetch_client
        searcher = search_client
        if executor is None:
            # 只建 httpx 客户端与 token broker,启动期不发请求;真实调用按需发生。
            knowledge_runtime = KnowledgeRuntime(settings=resolved)
            if fetcher is None:
                fetcher = build_fetch_client(resolved)
            if searcher is None:
                searcher = build_search_client(resolved)
            prompt_extractor = build_fetch_prompter(resolved)
            executor = HttpToolExecutor(
                knowledge=knowledge_runtime.client,
                fetcher=fetcher,
                searcher=searcher,
                prompter=prompt_extractor,
            )
        # 连接器网关只在配置了内部密钥时启用;未配置时目录只含内置工具。
        # 启动期不拉目录(首次 GET /v1/tools 才按账号请求,避免启动依赖)。
        gateway = connector_gateway
        if gateway is None and resolved.connector_internal_secret:
            gateway = ConnectorGateway(
                base_url=resolved.connector_base_url,
                internal_secret=resolved.connector_internal_secret,
                ttl_seconds=resolved.connector_catalog_ttl_seconds,
            )
        app.state.sandbox_runtime = runtime
        app.state.sandbox_provider = provider
        app.state.knowledge_runtime = knowledge_runtime
        app.state.fetch_client = fetcher
        app.state.search_client = searcher
        app.state.prompt_extractor = prompt_extractor
        app.state.http_executor = executor
        app.state.connector_gateway = gateway
        app.state.tool_runner = ToolRunner(
            settings=resolved,
            sandbox=provider,
            http=executor,
            connector=gateway,
            # 后台作业(job_*)需要独立短期事务读写 background_jobs/配额;
            # 其它工具不碰库,传 None 也能用(测试注入的假沙箱场景)。
            session_factory=getattr(app.state, "session_factory", None),
        )

    async def shutdown(app: FastAPI) -> None:
        runtime: SandboxRuntime | None = getattr(app.state, "sandbox_runtime", None)
        if runtime is not None:
            await runtime.aclose()
        knowledge_runtime: KnowledgeRuntime | None = getattr(
            app.state, "knowledge_runtime", None
        )
        if knowledge_runtime is not None:
            await knowledge_runtime.aclose()
        fetch_client: FetchClient | None = getattr(app.state, "fetch_client", None)
        if fetch_client is not None:
            await fetch_client.aclose()
        search_client: SearchClient | None = getattr(app.state, "search_client", None)
        if search_client is not None:
            await search_client.aclose()
        prompt_extractor: PromptExtractor | None = getattr(
            app.state, "prompt_extractor", None
        )
        if prompt_extractor is not None:
            await prompt_extractor.aclose()
        gateway: ConnectorGateway | None = getattr(app.state, "connector_gateway", None)
        if gateway is not None:
            await gateway.aclose()

    lifespan = build_lifespan(startup=startup, shutdown=shutdown)
    return create_service_app(
        name="tool-service",
        settings=resolved,
        lifespan=lifespan,
        routers=[(health_router, ""), (api_router, "/v1")],
        state={"token_verifier": token_verifier},
    )


app = create_app()
