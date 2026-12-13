# 活跃事项与路线图

> 未完成计划与事项状态的唯一真源（取代已归档的 feature-gap.md / tasks-m0*.md 与 2026-10·2026-11 缺口册）。
> 结构：**活跃**（真未完成）→ **已完成**（按时间倒序留档，保留设计文档指针）→ **暂缓**（写明恢复条件）。重构波次执行状态另见 [refactoring/roadmap.md](./refactoring/roadmap.md)。

## 活跃

- **接入形态（CLI / SDK / headless）**：目前只有 Web 控制台与桌面本地模式；无 CLI、无 SDK/Webhook、无 headless 入口。恢复条件=有外部集成需求。
- **桌面端体验补齐**：md/diff/审批渲染与 `shell.run` UI 未接（`apps/desktop`）；恢复条件=桌面端进入日常使用。
- **记忆检索升级（M1–M3）**：现状候选集固定取最近 200 条、后台巩固只有词面软删（0.92）、压缩摘要是自由文本。验收=向量/BM25 候选生成（三个月前的相关记忆可召回，2000 条下 recall@5 ≥0.95）、同 kind+作用域的语义合并（默认仍词面，开关打开才走低成本模型）、摘要产出「目标/约束/决策/待办」结构化字段且 token 预算不升。落点=`agent-orchestrator` 的记忆仓储与 `memory_sweeper`、`compaction`；机制见 [memory.md](contracts/memory.md)。
- **安全与发布加固**：PG/Redis 未启 TLS 且当前经公网 IP（见 [部署契约](operations/hybrid-deployment.md) §3.5）；`docs/operations/release.md` 的 nx release 目前只 bump JS 清单，Python 成员版本需手工对齐；`orjson` 3.12.0/3.13.0 的 4 条 PYSEC 无修复版本（langgraph/langsmith 运行时传递依赖），已按 `security/audit-allowlist.json` 临时豁免至 2026-12-31，上游发布修复后升级并删除豁免。
- **沙箱出网与计量**（2026-12-07 更新：策略/审计/计量已落地，执行面仍待 sandboxd）：
  - ✅ `deny | allowlist | public` 策略模型、规则校验与持久化（`sandboxes.egress_policy`）、sandboxd 下发、fail-closed 能力门禁（未声明支持的 provider 直接 400，不退化成 public）、内部判定端点 `/internal/egress/check` 与 `sandbox.egress` 审计已落地，契约见 [sandbox-egress.md](contracts/sandbox-egress.md)。
  - ✅ `sandboxMs` 计量已落地：销毁/过期/回收/重建四条路径写 `sandbox_usage_events`，`GET /v1/sandbox-usage` 按账号/工作区/网络模式汇总。
  - ⏳ 仍缺：sandboxd 侧 egress proxy（真实流量拦截）、凭据代理/surrogate token、出网体量计量。
  - 恢复条件=sandboxd 升级并启用 `WORKSPACE__SANDBOX_SANDBOXD_EGRESS_SUPPORTED=true`；对外多租户开放前必须完成。
- **step 级 token 成本**（2026-12-02 承接）：`run.step.v1` 的 payload 只有 node/phase/时间/状态，无 tokens 与 `checkpoint_id`，成本只能到 run 粒度；恢复条件=需要按节点看成本或按 checkpoint 归因时。
- **编排器内写工具的幂等台账**（2026-12-10）：`ToolRegistry.execute` 会丢掉 `idempotency_key`，MCP / `skill_run` / 记忆工具的写仍没有结果级幂等；已用「一条写一个超步」把重放窗口从整个 `tool_exec` 节点缩到单次调用，但语义仍是至少一次。验收=按 `(account_id, idempotency_key)` 落执行台账（claim + 结果快照 + 租约），同键重放回原结果；落点=`agent-orchestrator` 新表与 `ToolRegistry` 包装，契约同步 [recovery.md](contracts/recovery.md) §10。对话直答的 auto 写已补 `tool_call_id`，但客户端重发整条消息仍会重新生成 id（缺消息级幂等）。

### 通用 Agent 能力对标（2026-12-07 评估，待排期）

> 对照对象是 Muse / Manus / Genspark 这类云端通用 Agent 的公共能力面。优先级：**P0** = 缺了不构成通用 Agent；**P1** = 日常使用闭环；**P2** = 体验补强。每项只写现状、验收口径与落点，机制细节进对应契约。

- **P0-1 浏览器/电脑操作**：现状只有 `fetch` / `web_search` / `exec` / `run_code`，没有浏览器依赖，登录态站点与需要点击/填表的流程都做不了。验收=在沙箱内完成「打开 → 读取 → 点按/填表 → 提交 → 下载」全链路，截图与下载登记为 artifact，DANGER 动作走确认闸；orchestrator 与 tool-service 进程内不启动 Chromium。落点=`tool-service` 新增 browser executor、sandboxd 侧 Chromium 镜像、`workspace-service` live-view 通道、Web 接管 UI；契约见 [browser-tool.md](contracts/browser-tool.md)。
- **P0-2 定时/触发/主动任务**：现状无 automations 表与调度器，run 只能手动发起。验收=cron/单次/事件三类触发、occurrence 幂等、每次触发带预算上限与失败退避、完成/失败进通知。落点=`agent-orchestrator` 新增 automations 表与调度 worker（复用 jobs 表）、`/v1/automations`、Web `/automations` 页。
- **P0-3 知识库文档链路**：现状是纯文本同步入库 + 定长分块 + 可选重排，契约与边界见 [knowledge.md](contracts/knowledge.md)。缺口与验收：
  - **解析与结构化分块（K3）**：md/html/txt/pdf/docx 直接入库，标题/表格感知分块，子块带标题路径/页码/字符区间；落点 `knowledge-service` 的 parsing 与 chunking。
  - **增量与重嵌入（K5）**：`content_hash` 去重、同文档重建、整库 reembed；验收=同文档重入不产生重复块、换嵌入模型可重建。
  - **异步入库（K6）**：大文档先返回 `processing` 再轮询；验收=100 页 PDF 请求 <200ms 返回。
  - **引用溯源（K7）**：命中带标题路径/页码/字符区间，前端可跳到原文位置。
  - **检索评测（K8）**：30 条 golden + recall@5/MRR/延迟基线进 CI；先有尺子再调算法与参数。
  - **配额与集合（K9）**：账号级文档数/字节配额与集合分组，超限 429/400 语义明确。
  - **语义化默认值**：生产默认走 `gateway` 嵌入，rerank 可配置开启；落点 `llm-gateway` 嵌入/重排、`evalkit` 检索评测。
- **P0-4 产物生成/预览/打包**：现状只有单交付物下载，无 docx/xlsx/pptx/pdf 生成，无服务端预览与多文件打包。验收=四类文档可生成，PDF/Office 可预览，多产物可 zip 下载，artifact 带 MIME 与来源。落点=`tool-service` 文档工具、沙箱内 LibreOffice、`workspace-service` 预览/打包端点、Web `/changes`。
- **P0-5 无人值守安全边界**：策略/规则校验/审计/`sandboxMs` 已落地（见上方「沙箱出网与计量」）；仍缺 sandboxd 侧 egress proxy 的实际拦截、凭据代理（真实 secret 不进沙箱，只发短时 opaque token）、工具/MCP 输出提示注入过滤。验收=allowlist 模式下默认拒绝、被拒连接可审计、沙箱内读不到明文凭据。落点=`workspace-service` sandboxd provider 与策略表、`tool-service` 输出过滤；契约见 [sandbox-egress.md](contracts/sandbox-egress.md)。
- **P1-6 账号闭环**：现状无密码重置、无邮箱验证、无计费扣费（只有配额准入）。验收=邮箱验证 + 重置密码全流程；额度包/订阅与扣费口径明确。落点=`account-service` 认证与 usage ledger、`api-gateway` 回调、Web 登录/设置页。
- **P1-7 分享/导出/会话分支**：现状分享只是复制 URL，无只读分享页、无会话导出、历史轮次不可编辑、无消息分支。验收=artifact/会话签名分享（可撤销、可过期）、会话导出、消息分支切换。落点=`workspace-service` 分享 token、`agent-orchestrator` 会话导出与分支、Web。
- **P1-8 公开 API/SDK/CLI**：现状无第三方 REST scope、无幂等键、无平台 webhook、无 SDK/CLI/headless；`stream-token` 已实现但前端仍走网关代理 SSE。验收=第三方可凭 API Key/OAuth 建 run 并收 webhook；TS/Python SDK 与 CLI 可用；长流走直连或网关显式限流。落点=`account-service` scope、`api-gateway` 公开路由、`agent-orchestrator` webhook 投递、`apps/web` stream-token 接入。
- **P1-9 通知到达**：现状只有站内通知。验收=Web Push + 邮件（Resend 或等价）+ 通知偏好分区；定时任务完成后可触达。落点=`agent-orchestrator` 通知投影、`account-service` 邮件通道、Web Service Worker。
- **P1-10 连接器广度**：现状原生只有 GitHub（8 读 + 3 写），Notion 走 MCP。验收=Google Workspace（Gmail/Calendar/Drive）、Slack/飞书至少各一套读写工具，凭证走统一托管与刷新。落点=`connector-service` provider 注册表、[connector.md](contracts/connector.md)。
- **P2-11 多模态输出**：现状只有图片输入（且仅对话路径），无生成、无语音。验收=图片生成与 TTS/STT 经 `llm-gateway` 统一出口、计入用量与配额。落点=`llm-gateway` 新增生成/语音端点、`tool-service` 薄封装、Web 输入区。
- **P2-12 桌面端补齐**：现状只有 4 个工具、12 步、无 MCP/技能/审批。验收=桌面本地模式接 MCP、技能与审批渲染，补齐签名/公证与 CSP。落点=`apps/desktop/src/main/local/`、桌面 UI。

**取舍**：消费者支付/购物/电话/社交分发、组织/成员/多租户暂不跟进；Stripe、Resend、多区域仍按「暂缓」处理，恢复条件见文末。

## 已完成（按时间倒序留档）

- **~~内置工具服务拆分~~ ✅ 已完成（2026-10-25，P0/P1/P2）**：把 tool registry 从 orchestrator 拆成独立 `tool-service`（:8008，catalog/执行/审计，沙箱经 workspace-service），装配开关 `TOOL_SERVICE_ENABLED`。P0 只读工具（`read/glob/grep/list_dir`）、P1 受控写（`write/edit` + 读前置 + per-run 配额 + 审计富字段）、P2 `ask_question` 全栈（`awaiting_input` + `ask_gate` + answer API + 前端提问卡片）与 `search_knowledge` 代理已落地，旧 `code_*` 工具与 alias 已下线；设计与验收见 [工具服务契约](contracts/tool-service.md)(contracts/tool-service.md)。
- **~~M0-02 服务容器化~~ ✅ 已完成（2026-12-02 更新为 10 服务）**：`deploy/docker/python-service.Dockerfile`（10 个 Python 服务复用，`SERVICE` 选入口）+ `deploy/docker/web.Dockerfile` + `deploy/docker-compose.yml` 全量编排（postgres/redis/migrate/10 服务/web，:8080）；CI 增 `docker-build` job（= 重构 R-36 关闭）。生产编排见 `deploy/tencent/`（2026-11-11）。
- **~~M0-03 云 PG/云 Redis 接入~~ ✅ 已完成（2026-11-11，生产）**：生产已切自建 PostgreSQL 15 + Redis（与 sandboxd 同放腾讯云基础设施机，见 [部署契约](operations/hybrid-deployment.md) §1；当前应用机暂经公网 IP 访问且 PG/Redis 未启 TLS，属已知待加固项）；开发默认本机 compose Postgres（每服务独立库，2026-11-12 起）/本地 Redis；CI 用 `pgvector/pgvector:pg16` service container 跑 8 个服务的 `alembic upgrade + check`（不是连云实例）；限流已于 2026-11-10 切到 Redis（P0-5：配 `REDIS_URL` 走固定窗口，未配回退进程内，见 [design/rate-limiting.md](operations/rate-limiting.md)）。
- **~~CI 上线后~~ ✅ 已完成**：覆盖率阈值（R-31）、零网络硬门禁（R-32）、文档链接检查（`scripts/check-docs.sh`，CI `docs-check` job）。
- **~~文档漂移门禁~~ ✅ 已完成（2026-11-22）**：`scripts/check-doc-drift.cjs` 成为 `check-docs.sh` 第 5 项（CI `docs-check` 自动执行），机械核对服务端口、Python 覆盖率阈值、CI job/矩阵规模、前端业务域数量、版本字段数量、已删除路径引用、工程文档里的仓库路径存在性；时点快照（archive、旧 gap、refactoring RFC/复盘/基线）不参与现状校验。
- **~~P0-1 成本归因~~ ✅ 已完成（2026-11-09）**：网关按 litellm 本地价目表（含缓存价）算 `cost_usd` → 编排器透传 → `usage_events` 落库（新迁移）→ `/usage/summary` 出金额 → 用量页展示，并区分 platform/BYOK、单独统计未计价调用；契约见 [design/cost-attribution.md](contracts/cost-attribution.md)。残余 step/phase 拆分与 BYOK 审计随后续批次。
- **~~P0-3 用量可靠投递~~ ✅ 已完成（2026-11-09）**：`UsageReporter` 先写编排器 outbox（`usage.report.v1`，独立短事务）→ dispatcher 至少一次投递 → account 按 `(account_id, event_id)` 幂等落库（迁移 `a9d4f2c8b6e1`）；入队失败回退直连、未装配 `session_factory` 行为不变，开关 `USAGE_OUTBOX_ENABLED`；契约见 [design/usage-delivery.md](contracts/usage-delivery.md)。多副本 claim 锁/租约已于 2026-11-10 补齐（P0-4）；跨实例投递仍是每实例 dispatcher + 进程内总线（消费幂等兜底）。
- **~~P0-2 对话配额闸~~ ✅ 已完成（2026-11-09）**：对话直答（不建 run）现在同样受月度配额约束——`run_quota.enforce_monthly_quota` 在非流式与流式两个入口、调模型之前拦截（流的必须开流前，SSE 一旦 200 不能改状态码），非流式路径包 `UsageCollector` 并在事务提交后经 post-commit 上报 `run_id=None`；account 新增会话鉴权的 `GET /v1/usage/quota/me`，Web 用量页有配额进度条、composer 在 429 `quota.*` 时就地提示。残余：失败请求不补记、对话不占并发名额、无预算阈值通知（运维侧阈值告警已落地：orchestrator `alerts` 表 + `/internal/alerts`，见 observability §9.3）。
- **~~P0-6 MCP 出站 SSRF~~ ✅ 已完成（2026-11-09）**：出站地址收口到 `services/net_guard.py`（私网/元数据/回环/链路本地/保留/组播/CGNAT 全拒，IPv4 映射归一），`MCPClient` 首次发包前校验（覆盖 initialize/list/call 与 `/test`），`MCP_ALLOWED_HOSTS` 精确放行自建内网；注册期对字面 IP/localhost 名快速拒绝；工具面加载失败改为 warning 留痕；契约见 [design/mcp-security.md](contracts/mcp-security.md)。残余 DNS rebinding TOCTOU 窗口与出站拦截指标。
- **~~P0-4 多实例三处锁~~ ✅ 已完成（2026-11-10）**：outbox `claim` 在 PG 下 `FOR UPDATE SKIP LOCKED` + 租约（命中行 `available_at=now+lease`）；worker 心跳 `renew_lease`、收尾 `mark_succeeded/finish_failure` 均校验 `status=running + locked_by`；sandbox reaper 改 `claim_expired` 原子领取 + 三段式回写。残余：SQLite 极端多进程仍可能重复 destroy（PG 无此问题）。
- **~~P0-5 限流 Redis 化~~ ✅ 已完成（2026-11-10）**：`common.security.build_rate_limiter` 按 `REDIS_URL` 选 Redis 固定窗口（`INCR`+`EXPIRE` 原子计数、跨副本共享、故障 fail-open），未配则保持进程内滑动窗口；api-gateway 与 account 动态注册限流已接，compose 默认注入；契约见 [design/rate-limiting.md](operations/rate-limiting.md)。残余固定窗口 2× 边界、无集群/指标/路由级配额。
- **~~P0-7 管理面 RBAC/审计~~ ✅ 已完成（2026-11-10）**：`users.role`（user/admin，不进 JWT，每请求读库）+ `ADMIN_EMAILS` 引导名单（只升不降，兜底放行）+ append-only `audit_logs`（写动作与业务同事务、`admin.access.denied` 独立短事务、request_id/ip/user_agent）；account-service 新增 `/v1/admin/accounts`（列表/详情/配额/角色/状态）与 `/v1/admin/audit-logs`，停用同事务吊销 refresh token 与 sessions；Web 新增 `/admin` 管理台（仅 `me.role==='admin'` 显示入口，账号/审计两页签）；契约见 [design/admin-plane.md](contracts/admin-plane.md)。残余：admin 无细粒度 scope、access token 停用窗最长 1h、审计可被 DBA 改、读操作不审计。
- **agent 服务能力补齐（P0/P1 已全部落地，仅留残余）**：2026-11-09 复核出的 P0/P1 差距；其中 P0 项（多实例正确性、对话配额闸、MCP SSRF、管理面）决策后并入本表；P0-1 成本归因、P0-2 对话配额闸、P0-3 用量可靠投递、P0-6 MCP 出站 SSRF 已于 2026-11-09 落地，不再待决；多实例正确性（P0-4）与限流 Redis 化（P0-5）已于 2026-11-10 落地，不再待决；管理面 RBAC/审计（P0-7）已于 2026-11-10 落地，P0 七项全部关闭。工具策略引擎（P1-A）已于 2026-11-10 落地（参数级规则 + once/session/always 授权），应用级 hooks（P1-B，五事件 webhook）已于 2026-11-10 落地，恢复语义（P1-C：run 超时/优先级 + checkpoint 列表 + rewind/fork，契约见 [design/recovery.md](contracts/recovery.md)）也已于 2026-11-10 落地；MCP 协议双栈（P1-H：`2025-03-26` 有状态 / `2026-07-28` 无状态分流 + `server/discover` + 客户端 auto 协商，契约见 [design/mcp-dual-stack.md](contracts/mcp-dual-stack.md)）已于 2026-11-10 落地，四块机制骨架（A/B/C/H）全部收口；能力层已补三块：P1-L/M3 `web_search`、P1-L/M2 后台作业 `job_*` 与 P1-K 评测 harness + 平台成本看板均于 2026-11-10 落地；前端原地闭环（批次 3：消息复制/重新生成/编辑重发、会话内计划编辑、代码高亮、错误边界）亦于 2026-11-10 落地。跨实例持久 shell（M2 后半）已于 2026-11-15 落地：会话归属落 `shell_sessions` 表 + 所有者租约 + provider 按 pid 重连接管（e2b），错落实例从 404 改为明确 409，契约见 [design/persistent-shell.md](contracts/persistent-shell.md)。剩余是接入形态（CLI/SDK/headless）与桌面端体验，见本文「活跃」。

- **~~P1-L/M3 web_search~~ ✅ 已完成（2026-11-10）**：`tool-service` 目录新增 `web_search`（risk=READ、默认关），服务端出站调 tavily/brave 两提供方，返回 rank/title/url/snippet/notes；出口校验复用 `fetch` 的 `is_public_address`（并补 CGNAT 漏判）、https-only、解析失败拒绝、1MiB 上限、不跟随重定向；配置 `TOOL__SEARCH_ENABLED` + `TOOL__SEARCH_PROVIDER` + `TOOL__SEARCH_API_KEY`；契约见 [design/web-search.md](contracts/web-search.md)。残余：无缓存/提供方配额、摘要可能含注入文本。

- **~~P1-L/M2 后台作业 job\_\*~~ ✅ 已完成（2026-11-10）**：`tool-service` 目录新增 `job_start`（DESTRUCTIVE，立即返回 32 位 job*id）/`job_output`（READ，尾部日志 + 长轮询 + 惰性超时）/`job_kill`（WRITE，SIGTERM 进程组 → 1s → SIGKILL，幂等），作业元数据落 `background_jobs` 表（迁移 `0005_background_jobs`）、日志在沙箱 `/workspace/.tool-jobs/<job_id>/`；并发上限/保留期/运行时上限经 `TOOL\_\_JOB*\*`配置，默认关`TOOL\_\_JOBS_ENABLED`；契约与残余见 [design/background-jobs.md](contracts/background-jobs.md)。残余：无 sweeper（惰性超时）、不保证 at-least-once（`lost`）、日志仅尾部、无 setsid 时只杀直接子进程。
- **~~P1-K eval harness + 平台成本看板~~ ✅ 已完成（2026-11-10）**：
  ① 回归评测：`services/agent-orchestrator/agent_orchestrator/evals/`（`suites`/`runner`/`fakes`/`assertions`/`report` + CLI）用 `TestClient` 驱动真实 app（`ScriptedLLM` + `NetworkGuard` 零网络），每个用例独立临时库；`scripts/eval/eval.sh` 跑 3 个套件（chat-direct / task-approval / tool-policy）并与 `services/agent-orchestrator/evals/baseline.json` 比对事件集、工具集、token（>1.2× 告警）；报告写 `reports/eval/<UTC>.json`，退出码 0/1/2。
  ② 成本看板：account-service `GET /v1/admin/cost/summary?days=30`（UTC 自然日窗口，totals + by_source/by_day/by_model/top_accounts，未计价单独计数）；Web `/admin` 新增成本页签（7/30/90 天、统计卡、来源拆分、按天条形、模型与 Top 账号表）；契约见 [design/eval-and-cost-dashboard.md](contracts/eval-and-cost-dashboard.md)。残余：eval 已接 CI（2026-11-16，`e2e` job 第二步）、token 估算、基线需人工维护；成本聚合全表扫、无下钻/预算告警。
- **~~全仓统一评测平台~~ ✅ 已完成（2026-11-24）**：新增仅依赖标准库的 `packages/evalkit`（dataset/graders/adapter/runner/baseline/report/CLI），把 AO 回归 harness、检索排序、记忆抽取、对话多轮/澄清/拒答、工具参数级正确性与任务韧性（取消/失败恢复/fork/崩溃续跑）收成一套 `evals/` 数据集 + 基线门禁；`scripts/eval/platform.sh` 与 Nx `evalkit:eval` 接入 CI `e2e`；2026-11-25 补 Web 质量工作台 M0（`/evals` 总览 + `/evals/runs/:runId` 运行详情 + 用例抽屉，读 `public/eval` 静态快照）；同日完成 M1：新增 `services/eval-service`（:8009/`beauty_eval`，运行索引/用例分页/基线批准）、CI 上报脚本与网关前缀，页面优先读服务端、失败回退静态快照，漂移在入库时回填；同日完成 M2 跨运行对比（`GET /v1/compare` + `/evals/compare` 对比页，用例级回归/修复/新增/移除与通过率、tokens、耗时差值）；随后补数据集只读清单（`GET /v1/datasets` + `/evals/datasets`）与基线门禁治理（`/evals/gates`，绑定 dataset_version/用例数/30 天年龄）；随后完成运行详情摘要 + 服务端分页（500+ 用例不再推整份报告）、报告大字段对象存储（filesystem/COS，64KB 阈值）与保留期清理命令；2026-11-25 同日完成三项治理：报告下载审计（`eval_report_downloads` + `GET /v1/runs/{id}/download` + 内部密钥审计清单）、保留期常驻清理（`maintenance loop` + compose `eval-retention`）、COS 生命周期策略（`maintenance lifecycle`，默认 180 天 dry-run）；契约与 P1–P3 路线见 [design/agent-eval-platform.md](contracts/agent-eval-platform.md)。
- **~~批次 3 前端原地闭环~~ ✅ 已完成（2026-11-10）**：服务端新增 `POST /api/v1/conversations/{cid}/messages/{mid}/rewrite`（编辑重发 / 重新生成，SSE 帧与 `/messages/stream` 一致，仅最后一轮，被删消息挂活跃 run 时 409；与发消息共用 `_stream_turn`/`_prepare_turn`）；Web 对话区补最后一条消息的复制/重新生成/编辑重发操作行、会话内计划编辑（`PlanApprovalCard` → 既有 `PATCH /runs/{id}/plan`）、围栏代码高亮（`packages/design/src/components/markdown/highlight.ts` 轻量 tokenizer）、全局错误边界（`ErrorBoundary` + Sentry）。契约与落地位置见 [design/interaction-closure.md](contracts/interaction-closure.md)。残余：历史轮次不可改、高亮非语法树、错误边界不兜异步事件异常、桌面端未接。
- **~~/runs 列表分页 + 搜索~~ ✅ 已完成（2026-11-22）**：`GET /api/v1/runs` 从「固定 limit=50 数组」改为 keyset 游标分页 `{items, next_cursor}`（锚点 `(created_at, id)`、base64url 游标、坏游标 400 `run.bad_cursor`），并新增 `q` 同时匹配 title/goal（≤100 字）；前端看板与侧栏共用 `useInfiniteQuery`（缓存键 `['runs','page',q]`），看板补搜索框与「加载更多」、搜索无结果给空态，账号级状态流推送帧按 id 合并进已缓存分页、仅命中当前 q 才前插；旧数组响应仍兼容（滚动发布）。残余：无总数/跳页、`ILIKE '%q%'` 无索引加速。
- **~~对话直答流中断收口~~ ✅ 已完成（2026-11-22）**：对话流（`POST /messages/stream` 与 `/rewrite`）不发 `stream.end`，此前客户端遇到干净 EOF 既不报错也不清临时气泡，半截回复永远停在「正在回答」。现在 `apps/web/src/lib/conversation-stream.ts` 的 `streamTurn` 记录是否收到终态帧（`done`/`error`），EOF 仍未收到即抛 `stream.interrupted`；`use-chat-stream.ts` 按「meta 已到（用户消息已落库）」区分处理：中断/流中失败只重拉消息并提示「回复中断,已保存部分内容,可重新生成」（1.5s 后再刷一次兜服务端 finally 落库竞态），点「停止生成」（abort）同样重拉；开流前失败才把草稿还回输入框。不做 turn 级续传——服务端不缓存增量，只能重放已落库文字。回归见 `apps/web/src/lib/conversation-stream.test.ts` 与 `apps/web/src/features/chat/chat-stream.test.tsx`。
- **~~P1-J 通知持久化~~ ✅ 已完成（2026-11-16）**：站内通知从「连接内内存 diff、不建表」改成 `notifications` 表投影 —— 后台 sweeper 扫最近变化的 run，幂等落库（`uq_notifications_account_kind_dedupe` + `ON CONFLICT DO NOTHING`），7 个需关注状态的文案/色调/跳转路径随行落库；新增 `GET /v1/notifications`（游标分页 + `unread_count`）、`POST /{id}/read`、`POST /read-all`，`GET /stream` 支持 `Last-Event-ID` 从游标回放（断线重连不漏）；Web 通知中心改读服务端未读态，本地 store 收敛成纯 toast 池。契约见 [design/notifications.md](contracts/notifications.md)。残余：无浏览器通知授权/偏好分区、无邮件/推送外发、sweeper 延迟等于间隔（默认 30s）。

## 暂缓（写明恢复条件）

- **M0-13 内网/离线部署**：恢复条件=有内网交付需求；方案见 [architecture.md §10.3](./architecture.md)。
- Temporal/Inngest、Stripe、Resend、多区域：见 [architecture.md §0](./architecture.md#0-最终选型2026-10-拍板)（Langfuse 已于 2026-11-09 接入，见 [design/langfuse-observability.md](operations/langfuse-observability.md)）。对象存储已不在暂缓之列：生产交付物于 2026-11-22 切腾讯云 COS（`ARTIFACT_STORE=cos`，见 [部署契约](operations/hybrid-deployment.md)）。
