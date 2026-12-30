"""tool-service 配置。"""

from common.service_kit import ServiceSettings
from pydantic_settings import SettingsConfigDict


class Settings(ServiceSettings):
    """工具服务配置;环境变量前缀为 TOOL__(双下划线)。

    internal_secret 与 account-service 共享,用于换发账号 JWT 后调用
    workspace-service 的沙箱 API 与 knowledge-service 的检索 API;
    workspace_service_url / knowledge_service_url 即两者基地址。
    """

    model_config = SettingsConfigDict(
        env_prefix="TOOL__",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    service_name: str = "tool-service"
    # 本地默认连 deploy/docker-compose.yml 的 postgres:16(每服务独立库);
    # 测试走临时 SQLite、离线场景用 SQLite 覆盖,生产用 TOOL__DATABASE_URL 覆盖
    database_url: str = "postgresql+asyncpg://beauty:beauty@localhost:5432/beauty_tool"
    internal_secret: str = ""
    # 签发方 account-service 的集群内地址;auth_issuer 是 token 的 iss 公网标识,
    # 不能当 HTTP 基地址(边缘只路由 /api/*)。
    account_service_url: str = "http://127.0.0.1:8001"
    workspace_service_url: str = "http://127.0.0.1:8005"
    workspace_timeout_seconds: float = 60.0
    # P2:search_knowledge 经 HTTP 执行器代理到知识库(只读)。
    knowledge_service_url: str = "http://127.0.0.1:8006"
    knowledge_timeout_seconds: float = 20.0
    tool_timeout_seconds: float = 30.0
    sandbox_tool_ttl_seconds: int = 1800
    # 观测:trace 里是否记录工具参数原文(默认关,只记元数据)。
    log_content: bool = False
    # P1:写前必须先 read(file_reads 表),失败回 tool.read_required/tool.stale_read。
    read_before_write_enabled: bool = True
    # 单 run 写入配额(write/edit 成功次数与累计字节);超限回 tool.budget_exceeded。
    max_writes_per_run: int = 50
    max_write_bytes_per_run: int = 5 * 1024 * 1024
    max_tool_calls_per_run: int = 60
    # S6:执行期预留。预留行落 running 并带租约;租约时长必须显著大于单次调用
    # 的超时上限(EXECUTE_TIMEOUT_MAX=600s),否则长调用会被误判成崩溃而抢占。
    # 执行方按 cancel_poll_seconds 轮询取消标记,过小会放大数据库读压力。
    reservation_lease_seconds: float = 900.0
    cancel_poll_seconds: float = 0.5
    # P3:fetch 只读抓取公网文本(http/https);内网/回环/链路本地地址一律拒绝。
    # 会发起外部 I/O,因此属于 NETWORK_SWITCHES:测试默认钉成 False(零网络)。
    fetch_enabled: bool = False
    fetch_timeout_seconds: float = 15.0
    fetch_max_bytes: int = 1024 * 1024
    fetch_max_redirects: int = 3
    #: 允许抓取的主机(逗号分隔;空 = 任意公网主机)。example.com 含其子域。
    fetch_allowed_hosts: str = ""
    # P4:fetch 正文抽取(HTML→Markdown / PDF→文本,剥噪声后返回 title/
    # description/出链)。纯本地计算,不新增网络面;关掉则回退原始 HTML 文本。
    fetch_extract_enabled: bool = True
    # P1:fetch 结果缓存(秒):同 URL 在 TTL 内直接命中,不再出网;过期条目带
    # ETag/Last-Modified 做一次 304 协商复用正文;0 = 关闭缓存。
    fetch_cache_ttl_seconds: int = 900
    fetch_cache_max_entries: int = 128
    #: 缓存 Redis 地址;空 = 进程内 LRU(单副本)。多副本部署配 TOOL__REDIS_URL。
    redis_url: str | None = None
    # P2:fetch 的 prompt 定向抽取(经 llm-gateway 按问题抽取正文答案)。
    # 默认关闭(会调用模型、产生 token 用量);开启需配置网关地址与内部密钥。
    fetch_prompt_enabled: bool = False
    fetch_prompt_model: str = ""
    fetch_prompt_timeout_seconds: float = 20.0
    llm_gateway_url: str = "http://127.0.0.1:8003"
    # P2:fetch 礼貌抓取:遵守 robots.txt(按 host 缓存 1h;取不到/异常时放行)。
    fetch_robots_enabled: bool = True
    #: 同 host 两次出站请求的最小间隔(秒),0 = 不限速。
    fetch_per_host_min_interval_seconds: float = 0.5
    # P2:fetch 凭据注入(向 connector-service 取短时令牌,只附白名单主机)。
    # 默认关闭;开启需配置 connector_internal_secret 与 connector_base_url。
    fetch_connector_credentials_enabled: bool = False
    fetch_connector_timeout_seconds: float = 10.0
    # P1-L:web_search 由服务端出站调用搜索提供方(tavily / brave),模型只传
    # query 与 max_results;提供方与密钥由部署方配置。会发起外部 I/O,同样
    # 属于 NETWORK_SWITCHES:测试默认钉成 False(零网络)。
    search_enabled: bool = False
    search_provider: str = "tavily"
    #: 提供方 API key;为空时工具不可见(与 fetch_enabled 同口径)。
    search_api_key: str = ""
    #: 覆盖提供方基地址(必须 https;空 = 用提供方默认地址)。
    search_base_url: str = ""
    search_timeout_seconds: float = 10.0
    search_default_results: int = 5
    search_max_results: int = 10
    search_max_bytes: int = 1024 * 1024
    # 连接器(C2.4):tool-service 是连接器工具的唯一执行面。catalog 从
    # connector-service 的内部端点拉取(按账号 TTL 缓存),执行则 POST 到
    # /v1/connectors/{provider}/execute。internal_secret 为空表示未启用连接器,
    # /v1/tools 只返回内置工具(与 fetch/exec 的开关口径一致)。
    connector_base_url: str = "http://127.0.0.1:8004"
    connector_internal_secret: str = ""
    connector_catalog_ttl_seconds: float = 30.0
    # P1-L:exec 在工作区沙箱内执行 shell 命令(destructive,需人工确认)。
    # 一旦出现在启用目录里,orchestrator 的 plan 闸会对所有 run 触发确认,
    # 因此默认关闭;开启前请确认沙箱用 microsandbox + network=deny。
    exec_enabled: bool = False
    # P5:run_code 在沙箱内执行 Python 3 代码(destructive,需人工确认)。
    # 与 exec 同款风险:一旦出现在启用目录里,orchestrator 的 plan 闸会对所有
    # run 触发确认,因此默认关闭;开启前请确认沙箱用 microsandbox + network=deny。
    run_code_enabled: bool = False
    # P1-L/M2:job_* 三项后台作业工具(启动/读输出/终止)。job_start 是
    # DESTRUCTIVE,一旦启用会让 orchestrator 的 plan 闸对所有 run 触发确认
    # (与 exec/run_code 同款),因此默认关闭;作业跑在既有工作区沙箱里,
    # 默认无网络,沙箱被回收时作业状态记为 lost(不保证 at-least-once)。
    jobs_enabled: bool = False
    # P0-4:文档生成工具(docx/xlsx/pptx/pdf,risk=WRITE)。默认开启;
    # 关闭后四个工具在目录/详情/执行三处一致地"不存在"。
    documents_enabled: bool = True
    #: 单个作业最长运行秒数;超过后在下一次 job_output/job_kill 时标记 timeout 并终止。
    job_max_runtime_seconds: int = 600
    #: 单账号并发 running 作业上限;超限 job_start 回 tool.budget_exceeded。
    job_max_concurrent_per_account: int = 5
    #: job_output 未传 tail_chars 时的默认尾部字符数与上限。
    job_output_default_chars: int = 8000
    job_output_max_chars: int = 20000
    #: 作业目录与终态记录的保留小时数;job_start 时 best-effort 清理更早的。
    job_retention_hours: int = 24
