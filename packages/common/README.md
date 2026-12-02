# common

beauty-moon 服务基础设施共享库。架构定位见 `docs/architecture.md`。

当前内容:

- `common.errors`:统一业务错误模型(错误码是对外 API 契约的一部分)——
  `NotFoundError`(404)/`PermissionDeniedError`(403)/`ConflictError`(409)、
  `UpstreamError`(502,外部依赖失败)、`UnauthorizedError`(401,凭证不可信);
- `common.config`:`BaseAppSettings` 基类(env_file、service_name/env/log_level);
- `common.logging`:structlog 装配(dev 彩色、staging/prod JSON)与 `get_logger`;
  `bind_request_context`/`clear_request_context` 管请求级字段、`redact` 脱敏;
- `common.middleware`:观测装配(docs/operations/observability.md P0)——
  `RequestContextMiddleware`(纯 ASGI:request_id/traceparent、访问日志分级、
  慢请求、SSE 建连/关闭、未捕获异常带栈、上下文清理)、
  `install_app_error_handler`(AppError → JSON + error_code 日志)、
  `inject_request_headers`(httpx 出站透传);
- `common.metrics`:指标装配(docs/operations/observability.md P2)——进程内 Prometheus
  计数器/直方图(`http_requests_total`、`http_request_duration_seconds`、
  `run_outcomes_total`、`job_failures_total`、`llm_upstream_errors_total`)、
  `observe_*` 业务上报(service 默认取日志上下文)、
  `install_metrics_endpoint`(挂 `GET /internal/metrics`,`<SERVICE>__METRICS_ENABLED=false` 不注册);
- `common.sentry`:错误聚合装配(docs/operations/observability.md P1)——`<SERVICE>__SENTRY_DSN` 为空
  即完全不初始化;`before_send` 丢弃业务 4xx、脱敏请求头/cookie/query/body,
  并把 `request_id`/`trace_id`/`account_id`/`user_id` 写进 tags;
- `common.tracing`:链路追踪装配(docs/operations/observability.md P2)——`init_tracing` 建进程级
  provider(资源属性 service.name/deployment.environment/version、`<SERVICE>__TRACE_SAMPLE_RATIO`
  默认 0.1 父级采样);`<SERVICE>__OTLP_ENDPOINT` 空则零出口(span 只用于日志串联),
  配了才挂 OTLP/HTTP 批量导出;服务端 span 由 FastAPI 原生 telemetry 产生,探针与
  `/internal/metrics` 经 `exclude_telemetry` 排除,出站用 httpx 插桩自动注入 `traceparent`;
- `common.observability`:`install_observability(app, settings)`——一行同时装
  Sentry、指标端点与追踪(10 个服务的 `create_app` 统一调用);
- `common.auth`:`JwtVerifier`——OIDC IdP access token 校验与账号提取:
  OIDC 发现 + JWKS 拉取(TTL 缓存、未知 kid 触发刷新以支持密钥轮换)、
  RS256 签名 + `iss`/`aud`/`exp` 校验;账号来自可配置 claim,缺失即拒绝
  (绝不回退请求头);JWKS 不可达是 502(上游问题);fetcher 可注入,测试零网络;
- `common.artifacts`:交付物内容存储抽象(§7 阶段 B)——`ArtifactStore` 协议
  (put/get/delete)与 `FilesystemArtifactStore`(本地目录,键只允许安全字符、
  落盘前校验不越出存储根以防目录穿越,IO 走 `to_thread`);换 S3/MinIO 只需实现协议。

已落地:结构化日志(P0)、Sentry 服务端(P1)、进程内指标(P2)、OTel 追踪(P2)。
随实现逐步补齐:Web 侧 Sentry、GenAI 模型 span(semconv 稳定后)、FastAPI 公共依赖(分页/DB session 复用)、SSE 工具。

命令(仓库根执行):`npx nx lint common` / `npx nx format common` / `npx nx test common` / `npx nx run common:sync`
