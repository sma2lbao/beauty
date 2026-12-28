"""服务配置(env 前缀 AGENT_ORCHESTRATOR__,公共字段见 common.service_kit)。"""

from common.service_kit import ServiceSettings
from pydantic_settings import SettingsConfigDict

#: stdio MCP 允许拉起的命令(包管理/解释器入口);账号可配置但默认收口在这里
DEFAULT_MCP_STDIO_COMMAND_ALLOWLIST: list[str] = [
    "npx",
    "uvx",
    "node",
    "python",
    "python3",
    "bunx",
]


class Settings(ServiceSettings):
    model_config = SettingsConfigDict(
        env_prefix="AGENT_ORCHESTRATOR__",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    service_name: str = "agent-orchestrator"
    # 本地默认连 deploy/docker-compose.yml 的 postgres:16(每服务独立库);
    # 测试走临时 SQLite、离线场景用 SQLite 覆盖;
    # 生产用 AGENT_ORCHESTRATOR__DATABASE_URL 覆盖
    database_url: str = "postgresql+asyncpg://beauty:beauty@localhost:5432/beauty_agent"
    # SSE 活跃轮询间隔:前端已改为事件驱动,这里只决定「事件到浏览器」的延迟;
    # 0.5s 会让每个打开的会话每秒打两次库,1s 足够(S1 起步骤也在流里)。
    sse_poll_interval_seconds: float = 1.0  # 测试可调小
    sse_keepalive_polls: int = 30  # 每 N 次空轮询发一次 keep-alive 注释
    # 正文增量流(§6.3 token.delta.v1):run 执行时把模型正文边产出边落成事件,
    # 会话页据此显示实时进度。攒批口径是"字数或时长先到者",逐字写库会把
    # 一次 run 变成成百上千行事件。
    run_delta_streaming: bool = True
    run_delta_flush_chars: int = 240
    run_delta_flush_seconds: float = 0.25
    # 工具事件增量落库:每个工具完成即写 run.tool.called.v1(不再等图调用返回),
    # 进度帧(参数生成中/执行中)按时间节流写 run.tool.progress.v1。
    run_tool_events_streaming: bool = True
    run_tool_progress_min_interval_seconds: float = 0.4
    # 推理模型的思考内容如何呈现给前端(见 docs/contracts/turn-execution.md):
    # - off:不下发;
    # - status:只发"开始/结束"状态,前端显示"正在思考/已思考 N 秒"(默认);
    # - summary:厂商有摘要就发摘要,没有则退化为 status;
    # - raw:发原文(仅调试/自托管;原文可能含系统提示、PII,不用于用户面)。
    reasoning_display: str = "status"
    # 通知流(P1-9b):按账号轮询 run 状态变化并推送;扫描间隔与单次查询上限
    notifications_poll_interval_seconds: float = 2.0
    notifications_lookback_seconds: int = 120  # 只看最近 N 秒内有状态变更的 run
    notifications_batch_limit: int = 100
    # 通知持久化:后台 sweeper 把需要关注的 run 状态幂等落 notifications 表,
    # 关掉页面也能看到未读清单;间隔 <= 0 时只读表、不再写入(测试默认关)。
    notifications_enabled: bool = True
    notifications_sweep_interval_seconds: float = 30.0
    notifications_retention_days: int = 30  # 只清已读旧行,未读是待办不自动删
    # 主动告警(docs/operations/alerting.md):后台 sweeper 周期评估阈值规则,
    # 状态切换落 alerts 表并打 warning 日志(有 Sentry DSN 时一并上报)。
    # 判定只读本服务库;间隔 <= 0 关闭 sweeper。阈值默认值是按当前部署规模
    # 取的保守值,调整时以"噪声可接受"为准,不要为了少报警把阈值抬到永不触发。
    alerts_enabled: bool = True
    alerts_sweep_interval_seconds: float = 60.0
    alerts_cooldown_seconds: int = 900  # 去重桶宽度:同桶内同一状态只落一条
    alerts_outbox_backlog_seconds: int = 600
    alerts_run_stuck_seconds: int = 1800
    alerts_failure_window_seconds: int = 900
    alerts_failure_min_samples: int = 5  # 样本不足不判失败率(避免冷启动误报)
    alerts_failure_rate: float = 0.5
    alerts_job_failure_threshold: int = 3
    alerts_retention_days: int = 30  # 只清 resolved,firing 是待办不自动删
    # 交付物存储(§7 阶段 B):database = 内容留在 DB 列;filesystem = 落本地目录
    artifact_store: str = "database"
    artifact_root: str = "./.artifacts"
    # 外链文件抓取:工具/MCP 返回的 http(s) 文件链接(按扩展名白名单识别)下载成
    # 真实交付物,而不是只留一段 URL 文本。三个上限即内存/耗时边界:
    # 单文件字节、单个 URL 请求超时、一次最多抓几个(超出部分忽略)。
    artifact_download_enabled: bool = True
    artifact_download_max_bytes: int = 10 * 1024 * 1024
    artifact_download_timeout_seconds: float = 20.0
    artifact_download_max_files: int = 10
    # 附件本地最小版(M0-12):内容进 DB;单文件上限
    max_attachment_bytes: int = 10 * 1024 * 1024
    # 本地 worker(M0-04):run 的 plan/approve/resume/retry 入队执行。
    # 测试夹具显式关闭以保留同步语义。
    jobs_enabled: bool = True
    # 计划审批(§6.2):本 run 可用的工具里没有任何 DANGER 级工具时自动放行,
    # 有危险工具才中断等人工审批;执行阶段的危险动作确认闸不受此开关影响。
    plan_auto_approve: bool = True
    # 危险操作人工确认轮次上限(防确认循环);耗尽后直接提示重新授权/新建任务,
    # 停止返工中的无效重试。只读 shell 命令降级为 auto,不占用该额度。
    max_confirm_cycles: int = 3
    jobs_poll_interval_seconds: float = 0.5
    jobs_lease_seconds: int = 60
    # 中断超时(P0-2):awaiting_approval / awaiting_confirmation 停留超过阈值后
    # 自动按"拒绝"处理——审批超时 → blocked(可 resume);确认超时 → 跳过危险写
    # 继续验收。0 = 关闭该类超时;sweeper 仅在 jobs_enabled 且至少一类 > 0 时启动。
    approval_timeout_seconds: int = 0
    confirmation_timeout_seconds: int = 0
    # 交互提问超时(tool-service §10.6):awaiting_input 停留过久自动按 decline
    # 收场。默认 900(开启)——提问无人回答会让 run 永久挂起、checkpoint 堆积;
    # 审批/确认默认 0 是因为它们面向运维动作,暴露面不同。0 = 关闭。
    question_timeout_seconds: int = 900
    interrupt_sweep_interval_seconds: float = 15.0
    # 单 run 执行超时(P1-C,见 docs/contracts/recovery.md):生效值 = run.timeout_seconds
    # 覆盖,否则用这里的全局默认;基准是 coalesce(started_at, created_at)。超时后
    # 条件更新为 failed 并记 run.timeout.v1。0 = 关闭(默认),sweeper 仅在
    # jobs_enabled 且 > 0 时启动。
    run_timeout_seconds: int = 0
    run_timeout_sweep_interval_seconds: float = 30.0
    # 崩溃续跑(P1-C,见 docs/contracts/recovery.md §8):执行中(planning/running)但
    # 已静默超过 grace 秒、且没有 live job 的 run,由 sweeper 入队 recover 从最近
    # 的图 checkpoint 续跑。interval <= 0 关闭 sweeper(默认开启,依赖 jobs_enabled)。
    run_recovery_grace_seconds: int = 60
    run_recovery_sweep_interval_seconds: float = 30.0
    # 自动化任务(P0-2,见 docs/contracts/automations.md):总开关;关闭时 API 409、
    # 调度器不启动。调度 tick 与 sweeper 同构,run 执行仍复用 jobs 表。
    automations_enabled: bool = True
    automation_tick_interval_seconds: float = 5.0
    automation_batch_limit: int = 50
    automation_misfire_grace_seconds: int = 300
    automation_dispatch_max_attempts: int = 3
    automation_dispatch_backoff_base_seconds: int = 60
    automation_dispatch_backoff_max_seconds: int = 1800
    automation_failure_backoff_base_seconds: int = 300
    automation_failure_backoff_max_seconds: int = 21600
    automation_max_consecutive_failures: int = 5
    automation_default_token_budget: int = 100000
    automation_default_rate_limit_max: int = 50
    automation_default_rate_limit_window_seconds: int = 3600
    automation_max_concurrent_runs_default: int = 1
    automation_max_triggers_per_automation: int = 10
    automation_max_per_account: int = 50
    automation_max_chain_depth: int = 5
    automation_event_payload_max_bytes: int = 8192
    automation_occurrence_retention_days: int = 90
    automation_event_retention_days: int = 30
    # 关闭兜底(AppContainer.stop,见 docs/contracts/recovery.md §11):单个后台任务/
    # 资源关闭最多等这么久。超时只记一条 warning 并放手——避免一个永不完成的
    # await 让进程/测试退出无限挂住;正常关闭远快于此值。
    stop_timeout_seconds: float = 5.0
    # Skill manifest 目录(M0 本地:仓库 skills/;为空时自动定位仓库根)
    skills_dir: str = ""
    # MCP Client:允许账号使用 MCP 工具(HTTP 目录来自 connector-service,stdio 本地沙箱)
    mcp_enabled: bool = True
    mcp_secret: str = "dev-mcp-secret-change-me"
    # 出站 SSRF 校验:应用级 hooks 的 webhook 目标允许的精确主机(小写比较)
    mcp_allowed_hosts: list[str] = []
    # stdio 型 MCP(P2):在沙箱内拉起 MCP 进程,经 stdio JSON-RPC 调工具。
    # 需要 sandbox_enabled 同时为真(没有沙箱客户端时 test 端点明确报错、
    # tool_specs 跳过 stdio server);network=public 是 P2 的临时口径,
    # P4 再用出网 allowlist 收口。
    mcp_stdio_enabled: bool = False
    mcp_stdio_network: str = "public"
    mcp_stdio_sandbox_ttl_seconds: int = 1800
    mcp_stdio_python_image: str = "python"
    mcp_stdio_node_image: str = "node"
    mcp_stdio_command_allowlist: list[str] = list(DEFAULT_MCP_STDIO_COMMAND_ALLOWLIST)
    # 公开 MCP Server(M3 本地版):API Key 入口
    mcp_server_enabled: bool = True
    account_service_url: str = "http://127.0.0.1:8001"
    mcp_resource_url: str = "http://127.0.0.1:8002/mcp"
    # HTTP MCP 连接目录与执行面(connector-service);stdio 不经这里。
    connector_base_url: str = "http://127.0.0.1:8004"
    connector_internal_secret: str = ""
    connector_mcp_timeout_seconds: float = 15.0
    # 模型网关(架构 §5 唯一出口):enabled=false 时 plan/execute 走确定性桩
    llm_enabled: bool = False
    llm_gateway_url: str = "http://127.0.0.1:8003"
    llm_model: str | None = None  # None:走网关默认路由
    llm_timeout_seconds: float = 60.0
    # 网关调用重试(P0-7):429/5xx/连接错误按指数退避重试;4xx 业务错误不重试。
    # 流式只在"开流前"重试——增量一旦发出,重发会拼出重复正文。
    llm_retry_attempts: int = 2
    llm_retry_backoff_seconds: float = 1.5
    # P1-G 模型路由(见 docs/contracts/model-routing.md):GET /v1/models 的可用模型
    # 60s 缓存 TTL;网关不可达时回退 LLM_AVAILABLE_MODELS(空 = 不校验模型白名单)。
    llm_models_cache_seconds: float = 60.0
    llm_available_models: list[str] = []  # 网关不可达时的白名单回退(空 = 不校验)
    # P1-G 多模态:直接对话把用户消息里绑定的图片附件以 data URL 注入模型输入。
    # 张数与字节双上限(单张 + 合计),超限从最近往前截断,避免一次请求撑爆网关。
    llm_image_max_count: int = 4
    llm_image_max_bytes: int = 5_242_880
    llm_image_max_total_bytes: int = 10_485_760
    # P0-3 token 预算:单次执行(plan 或 approve 的一次图调用)允许的最大模型用量,
    # 0 = 不限制。用尽时该次执行 failed(可在新 run 里续做)。
    run_token_budget: int = 0
    # run 级任务清单(M4,见 docs/contracts/tool-execution.md 第 13 节):模型用
    # todo_write 覆盖写清单,快照落 runs.todos(一行 JSON),变更落
    # run.todo.updated.v1;execute 每轮把最新清单注入提示词。默认开——
    # 清单是纯增量收益,不用清单的 run 行为不变。
    todo_enabled: bool = True
    todo_max_items: int = 20
    todo_max_content_chars: int = 200
    # 子代理委派(P1-E,见 docs/contracts/subagents.md):父 run 通过 spawn_subagent
    # 起一个子 run 并把结论回喂。默认开——不用子代理的 run 行为不变。
    subagent_enabled: bool = True
    # 每个父 run 最多派生几个子代理(防止模型无限扩散)
    subagent_max_per_run: int = 3
    # 允许嵌套的深度:1 = 子代理不能再派子代理(spawn 工具也不在子 run 暴露)
    subagent_max_depth: int = 1
    # 子代理默认超时与参数上限
    subagent_timeout_seconds: float = 600.0
    subagent_summary_max_chars: int = 4000
    subagent_task_max_chars: int = 4000
    subagent_max_tools: int = 12
    # 异步等待(L2,subagents.md §6.1):父 run 停在 awaiting_subagent 等子 run
    # 终态唤醒。子 run 超过这个时长仍未终态时由等待 sweeper 取消子 run(级联
    # 取消)并唤醒父 run;0 = 不限时(只能靠取消或漏唤醒补偿收尾)。
    subagent_wait_timeout_seconds: float = 3600.0
    # 等待 sweeper 的扫描间隔:<= 0 关闭(测试与不需要补偿的部署可关)。
    subagent_wait_sweep_interval_seconds: float = 30.0
    # 工具(架构 §8):execute 走 function-calling 调各能力提供方(文档/知识库;
    # 代码类工具由 tool-service 提供,见下方的 tool_service_enabled)
    tools_enabled: bool = False
    # 内置工具服务(docs/contracts/tool-service.md):开启后内置工具的目录与执行
    # 全部委托给 tool-service(:8008);关闭时退回进程内注册表(仅文档/知识库;
    # 代码类工具只由 tool-service 提供)。
    tool_service_enabled: bool = False
    tool_service_url: str = "http://127.0.0.1:8008"
    tool_service_timeout_seconds: float = 35.0
    # 技能提供方:未开启的能力不暴露给模型(能力即权限边界)
    documents_enabled: bool = False
    documents_root: str = "./.documents"
    documents_max_bytes: int = 200_000
    # 企业知识库(§9):search_knowledge 工具经 knowledge-service 检索
    knowledge_enabled: bool = False
    knowledge_service_url: str = "http://127.0.0.1:8006"
    knowledge_timeout_seconds: float = 30.0
    # 输入区 @ 引用(composer-context-and-commands.md §7):把用户显式选择的知识
    # 文档/交付物/沙箱文件按 id 解析成正文块,注入本轮提示词。开关关闭时携带
    # context_refs 的请求 409 context_ref.unavailable(不静默丢引用)。
    context_refs_enabled: bool = True
    context_refs_max_items: int = 10
    context_refs_max_chars: int = 20_000
    context_refs_per_ref_chars: int = 8_000
    # 输入区 @ 连接器(§7.6):按 provider 过滤本轮可用工具并落 run 快照。
    connector_providers_enabled: bool = True
    # 长期记忆(§6.7 记忆模块):跨会话保留的用户偏好/事实/项目笔记。
    # 与知识库的分工:知识库是"文档"检索(显式工具),记忆是"对话沉淀"(自动召回)。
    # 存储走 orchestration 自己的 memories 表(账号隔离 + 工作区归属),
    # recall 结果按相关性拼进系统提示,不是把整库塞给模型。
    memory_enabled: bool = True
    memory_recall_limit: int = 5
    memory_recall_max_chars: int = 2000
    # 程序性记忆(kind=procedure)常驻注入的字符预算;0 = 关闭常驻约定块。
    # 与召回互补:约定不按相关性过滤(否则模型不知道去查),但仍受预算约束。
    memory_convention_max_chars: int = 2000
    memory_max_content_chars: int = 8000
    memory_max_entries_per_account: int = 2000
    # 核心记忆(injection_mode=always)常驻注入的字符预算;0 = 关闭核心块。
    memory_core_max_chars: int = 1200
    # 写入前敏感信息过滤(API key/token/私钥/银行卡);关掉只建议在隔离环境。
    memory_sensitive_filter_enabled: bool = True
    # 新旧事实替代阈值:同 kind/同作用域且词面相似度 >= 该值的旧条目会被标为
    # 失效并保留替代链;0 = 关闭(只累积不替代)。note/procedure 不参与。
    memory_conflict_threshold: float = 0.8
    # 自动抽取置信度低于该值时进人工复核队列而不是直接落库;0 = 关闭复核队列
    # (保持既有"抽取即落库"行为)。模型未给 confidence 时按 0.5 计,
    # 因此开启复核建议设 0.6 左右,让不确定的候选先等人工确认。
    memory_review_confidence_threshold: float = 0.0
    # 单个 run 在 1 小时内最多写入多少条记忆(0 = 不限);防模型刷屏/投毒。
    memory_max_writes_per_run: int = 20
    # 0 = 不过期(只按容量与手动删除治理);>0 时写入时算 expires_at
    memory_default_ttl_days: int = 0
    # 记忆二期(P2):自动抽取/近重复巩固/周期清理。抽取需要 LLM 且会把对话
    # 内容写进长期记忆(默认 account 级、跨工作区可见),属隐私敏感行为,**默认关**;
    # 显式开启后受 memory_extraction_min_messages 节流(每累计 N 条会话消息抽一次,
    # 0=关闭该调用方)。巩固按词面相似度合并近重复,pinned 永不删除;sweeper
    # 周期清理过期记忆。run 完成路径不依赖 outbox(提交后回调),见 memory_extraction。
    memory_auto_extract_enabled: bool = False
    memory_extraction_min_messages: int = 6
    memory_extraction_max_items: int = 5
    memory_extraction_max_chars: int = 1200
    memory_dedupe_threshold: float = 0.9
    memory_consolidation_enabled: bool = True
    memory_consolidation_threshold: float = 0.92
    # 周期清理/巩固间隔秒;<=0 = 不起后台 sweeper(测试里钉 0 关掉)。
    memory_sweep_interval_seconds: float = 3600.0
    # 语义嵌入(P2):local = 进程内 256 维确定哈希(零网络);gateway 走
    # llm-gateway 的 /v1/embeddings(默认模型 bge-m3),失败自动回退 local。
    memory_embedding_provider: str = "local"
    memory_embedding_model: str = "bge-m3"
    memory_embedding_timeout_seconds: float = 10.0
    # 检索重排(P3-C):MMR 多样性 lambda,1.0 = 关闭(纯相关性);越低越偏向
    # 覆盖不同主题,避免同一句话的近重复条目占满召回预算。
    memory_mmr_lambda: float = 0.7
    # 重嵌入维护:单次 POST /memories/reembed 最多处理多少条(按批调用,
    # 避免一次请求把账号全部历史向量都重算一遍)。
    memory_reembed_batch: int = 200
    # 记忆提供方(P3-C):local = 进程内表;remote = 外部 HTTP 记忆服务(自有契约);
    # mem0 / zep = 厂商适配(见 services/memory_vendors.py)。远端不可用时注入
    # 路径回退本地,不阻断对话。
    memory_provider: str = "local"
    memory_remote_base_url: str = ""
    memory_remote_timeout_seconds: float = 10.0
    # 厂商适配(mem0/Zep):API key 为空时装配会告警并回退本地;base_url 留空用
    # 厂商默认地址(自建/代理时覆盖)。Zep 的账号即 user 图,Zep 侧不按工作区
    # 过滤(工作区只写 metadata),需要隔离时的做法见 docs/contracts/memory.md 7.4。
    memory_vendor_api_key: str = ""
    memory_vendor_base_url: str = ""
    memory_vendor_timeout_seconds: float = 10.0
    # 短期上下文压缩(§6.7):早期轮次折叠成摘要,原文仍保留(审计/回放不受影响)。
    # 阈值按估算 token 计(中文约 1 字/token),超过后把"最老的一批"折叠进摘要。
    context_compaction_enabled: bool = True
    context_compact_threshold_tokens: int = 6000
    context_keep_recent_messages: int = 8
    context_summary_max_chars: int = 2000
    # 上下文工程管线(P1-F,§7.1):把「AGENTS.md 注入 + 技能卡片 + 记忆段 +
    # 短期压缩 + 大结果 offload」收敛成一条可插拔管线。默认全开;缺沙箱/
    # 缺模块时各段自行降级(不阻断 run),总开关关闭时退回旧提示词装配。
    context_pipeline_enabled: bool = True
    # 分段注入顺序;值域 agents_md/skills/memory,未知段忽略(空表回退默认序)
    context_section_order: list[str] = ["agents_md", "skills", "memory"]
    # AGENTS.md(§6.4):从沙箱工作区按相对深度发现并注入,多文件合并限预算
    context_agents_md_enabled: bool = True
    context_agents_md_names: list[str] = ["AGENTS.md"]
    # 全部命中文件合并后的注入预算(超出按文件顺序截断,末尾标注)
    context_agents_md_max_chars: int = 4000
    # 单文件注入预算:防止一个超大 AGENTS.md 挤掉后面的文件
    context_agents_md_file_max_chars: int = 2000
    # 发现范围:相对工作区根的最大目录深度与最多文件数(防遍历失控)
    context_agents_md_max_depth: int = 2
    context_agents_md_max_files: int = 8
    # 大工具结果 offload(§6.6):超过阈值时完整内容写入沙箱工作区文件,
    # 消息里只留引用信封 + 预览;模型需要细节时用 read_offloaded 分段回读。
    # 阈值取 8000:低于工具服务 25K 的硬上限,覆盖"长但还能塞进上下文"区间。
    context_offload_enabled: bool = True
    context_offload_threshold_chars: int = 8000
    context_offload_preview_chars: int = 1200
    # offload 落盘目录(相对沙箱工作区根,只允许在其下读写)
    context_offload_dir: str = ".agent/offload"
    # 单次落盘硬上限:超出部分截断并在信封里标注(防撑爆沙箱配额)
    context_offload_max_chars: int = 200_000
    # SKILL.md 渐进加载(§6.5):系统提示常驻短卡片,正文由 load_skill 分页拉取
    context_skill_loading_enabled: bool = True
    # 卡片预算(~100 token):保证多个技能同时可见仍不挤占正文上下文
    context_skill_card_max_chars: int = 400
    # load_skill 单页正文大小(过小会多次往返,过大等于没做渐进加载)
    context_skill_body_page_chars: int = 4000
    # 上下文相关沙箱操作(AGENTS.md 发现/offload 读写)复用沙箱的 TTL(秒)
    context_sandbox_ttl_seconds: int = 900
    # 事务性 outbox(§6.3/§8):run 事件与业务同事务入发件箱,再由 dispatcher
    # 至少一次投递(失败退避重试);阶段 A 用进程内总线
    outbox_enabled: bool = False
    outbox_dispatch_interval_seconds: float = 1.0
    outbox_batch_size: int = 50
    outbox_max_attempts: int = 5
    # 用量上报的可靠投递(P0-3):配置了 account 上报器时,用量先写 outbox
    # 再由 dispatcher 至少一次投递(event_id 幂等);关掉则退回直连 POST。
    # 与 outbox_enabled 独立:只跑用量投递也需要 dispatcher。
    usage_outbox_enabled: bool = True
    # 交付物自动入库(§8 摄取):消费者把 run.delivered.v1 推进 knowledge-service
    knowledge_ingest_enabled: bool = False
    # 交付物镜像到 workspace-service(§7:artifacts 归属 workspace)
    workspace_enabled: bool = False
    workspace_service_url: str = "http://127.0.0.1:8005"
    workspace_timeout_seconds: float = 30.0
    # 沙箱(接入 workspace-service 内部 /v1/sandboxes;P1 仅基础设施,
    # 不向模型暴露工具)。enabled=false 时不起客户端,行为与之前完全一致
    sandbox_enabled: bool = False
    sandbox_service_url: str = "http://127.0.0.1:8005"
    sandbox_timeout_seconds: float = 60.0
    # 上传技能包执行(P3-C:skill_run 工具在沙箱内跑 entrypoint)。
    # 需要 sandbox_enabled + workspace_enabled 同时为真;sandbox 内网络默认 deny,
    # 由 run 快照里的 skill_network 决定(上传校验只允许 deny/public)。
    skill_execution_enabled: bool = False
    skill_python_image: str = "python"
    skill_node_image: str = "node"
    skill_sandbox_ttl_seconds: int = 900
    skill_exec_timeout_seconds: int = 600
    skill_max_output_files: int = 10
    skill_max_output_bytes: int = 100_000
    # 应用级 hooks(P1-B,design/hooks.md §7):账号配置的出站 webhook,
    # 在五个生命周期挂点被调用。默认关闭——关闭时 API 全 409 hooks.disabled,
    # 执行侧零开销(不加载快照、不建 HTTP 客户端)。
    hooks_enabled: bool = False
    #: 单次 hook 请求超时上限(实际取 min(本值, hook 列, 30 秒))。
    hooks_timeout_seconds: float = 3.0
    #: hook 调用失败(超时/连接失败/非 2xx)时的语义:false=放行(warning),
    #: true=拒绝(hooks_fail_closed,仅 PreToolUse 生效)。
    hooks_fail_closed: bool = False
    #: 单账号 hook 条数上限(超出 409 hooks.too_many)。
    hooks_max_per_account: int = 20
    #: 仅调试用:允许 http:// target(生产必须 https)。
    hooks_allow_http: bool = False
    # 浏览器直连时的跨域白名单(dev 默认 Vite;prod 用 JSON 数组覆盖)
    cors_allow_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]
    # 鉴权(架构 §10):auth_* 字段与启动校验继承自 ServiceSettings——
    # 账号来自签名 claim(自建 IdP 即 account-service);X-Account-Id 临时头
    # 仅保留为显式关闭鉴权(AUTH_ENABLED=false)的部署语义。
    # 服务间调用(§5):一律经 account 的内部 issue 端点换账号 token——
    # 账号来自签名 claim,不再有 X-Account-Id 裸调路径;
    # 必须与 account 的 ACCOUNT__INTERNAL_SECRET 一致,未配置时调用下游即报错
    internal_auth_secret: str = ""
