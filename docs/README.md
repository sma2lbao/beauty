# 文档索引

> 本文件是 docs/ 的唯一入口：一份文档管一件事，先看这里再找文档（playbook §12.2 地图落地）。
> 过期文档不再保留副本（2026-12-02 起「归档即删」，见 playbook §12.3），取回用 `git log -- <path>`。新增/下线文档时更新本表。

## 当前文档（单一真源）

| 路径                                                                                      | 角色                                                                                                     | 维护者     | 更新时机                   |
| ----------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------- | ---------- | -------------------------- |
| [AGENTS.md](../AGENTS.md)                                                                 | 工程约定（命令/风格/禁止事项）                                                                           | Lead       | 约定变化时                 |
| [docs/README.md](./README.md)                                                             | 文档索引（本文件，唯一入口）                                                                             | Lead       | 文档增删时                 |
| [docs/architecture.md](./architecture.md)                                                 | 目标架构（唯一现行版本：服务边界/数据流/技术选型/ADR 001-012）                                           | Lead       | 架构变更（配 ADR）         |
| [docs/roadmap.md](./roadmap.md)                                                           | 活跃事项与未完成计划（唯一真源；已完成项按批次留档）                                                     | Lead       | 事项状态变化时             |
| [docs/local-dev.md](./local-dev.md)                                                       | 本地开发与 troubleshooting                                                                               | Lead       | 脚本或端口变化时           |
| [docs/observability.md](./observability.md)                                               | 日志/指标/追踪约定（可观测性契约）                                                                       | Lead       | 观测设施变化时             |
| [docs/security.md](./security.md)                                                         | 安全策略与漏洞处置（扫描口径/允许清单/依赖自动更新）                                                     | Lead       | 扫描链路或豁免变化时       |
| [docs/release.md](./release.md)                                                           | 发布流程（版本策略/发版步骤/回滚/收口 checklist）                                                        | Lead       | 发布流程或版本口径变化时   |
| [docs/refactoring-playbook.md](./refactoring-playbook.md)                                 | 重构流程（流程/门禁/模板/指标；W0–W6 已全部收口）                                                        | Lead       | 流程变化时                 |
| [docs/refactoring/rfc/](./refactoring/rfc/)                                               | 单个重构项的 RFC（立项时冻结，历史存档）                                                                 | 该片 owner | 立项时                     |
| [docs/refactoring/roadmap.md](./refactoring/roadmap.md)                                   | 重构波次路线图与执行状态（W0–W6 收口档案，不再更新）                                                     | Lead       | 波次收口时                 |
| [docs/refactoring/baseline.md](./refactoring/baseline.md)                                 | 重构基线表（各波立项实测存档，不再更新）                                                                 | Lead       | 波次收口时                 |
| [docs/refactoring/verification/](./refactoring/verification/)                             | 每波验证报告（门禁实测 + 指标对比）                                                                      | verifier   | 波次收口时                 |
| [docs/refactoring/retro/](./refactoring/retro/)                                           | 每波复盘（教训与流程改进）                                                                               | Lead       | 波次收口时                 |
| [docs/design/tool-service.md](./design/tool-service.md)                                   | 内置工具服务（catalog 15 工具/执行/审计/ask_question/幂等预留）                                          | Lead       | 工具契约变化时             |
| [docs/design/hybrid-deployment.md](./design/hybrid-deployment.md)                         | 当前部署主线（Vercel + 腾讯云应用机 + 同 VPC 基础设施机 PG/Redis/sandboxd）                              | Lead       | 部署形态或平台变化时       |
| [docs/design/github-cd.md](./design/github-cd.md)                                         | GitHub 自动部署（CD）：CI 绿唯一触发、镜像推送、强制命令 SSH、迁移纪律与自动回滚                         | Lead       | 发布流程或执行通道变化时   |
| [docs/design/cd-env-management.md](./design/cd-env-management.md)                         | 部署环境变量管理：分层文件/归属清单/最小注入/多节点角色/密钥生命周期                                     | Lead       | 配置分层或部署拓扑变化时   |
| [docs/design/byok.md](./design/byok.md)                                                   | BYOK 设计（信任边界/解析与回退/信封 v2 与 KMS/轮换/配置/威胁模型）                                       | Lead       | BYOK 契约或 KMS 形态变化时 |
| [docs/design/cost-attribution.md](./design/cost-attribution.md)                           | 成本归因与用量计价（网关价目表单源/缓存价/未计价语义/billing_source/account 聚合/前端展示）              | Lead       | 计价口径或成本字段变化时   |
| [docs/design/usage-delivery.md](./design/usage-delivery.md)                               | 用量可靠投递（outbox 至少一次/event_id 幂等/开关/失败语义）                                              | Lead       | 投递链路或幂等键变化时     |
| [docs/design/mcp-security.md](./design/mcp-security.md)                                   | MCP 出站安全（SSRF 校验/白名单/降级可见/残余与失败语义差异）                                             | Lead       | MCP 出站或安全策略变化时   |
| [docs/design/rate-limiting.md](./design/rate-limiting.md)                                 | 限流后端（内存滑动窗口回退/Redis 固定窗口/键设计/fail-open/残余）                                        | Lead       | 限流后端或配置变化时       |
| [docs/design/admin-plane.md](./design/admin-plane.md)                                     | 管理面 RBAC/审计（角色源与判定/管理 API/append-only 审计/前端 /admin）                                   | Lead       | 管理面权限或审计契约变化时 |
| [docs/design/tool-policy.md](./design/tool-policy.md)                                     | 工具策略引擎（参数级规则/优先级/会话授权/once-session-always/API 与前端契约）                            | Lead       | 策略语义或授权模型变化时   |
| [docs/design/hooks.md](./design/hooks.md)                                                 | 应用级 hooks（五挂点/命令协议/端口/失败语义/安全默认关闭/残余）                                          | Lead       | hooks 挂点或协议变化时     |
| [docs/design/recovery.md](./design/recovery.md)                                           | 恢复语义（墙钟超时/优先级/检查点/rewind/fork/崩溃续跑/取消边界/副作用台账/停服兜底）                     | Lead       | 超时、回退或分叉语义变化时 |
| [docs/design/mcp-dual-stack.md](./design/mcp-dual-stack.md)                               | MCP 双栈（2025-03-26 与 2026-07-28 分流/server-discover/客户端自动协商/兼容矩阵）                        | Lead       | MCP 协议版本或分流变化时   |
| [docs/design/context-engineering.md](./design/context-engineering.md)                     | 上下文工程管线设计（压缩/offload/SKILL.md 渐进/AGENTS.md，含实施记录）                                   | Lead       | 上下文策略或实现变化时     |
| [docs/design/knowledge-and-memory-upgrade.md](./design/knowledge-and-memory-upgrade.md)   | 知识库与记忆对标 + 改造清单（主流方案矩阵、pgvector/混合检索、记忆索引化与语义巩固、里程碑）             | Lead       | 知识库或记忆路线变化时     |
| [docs/design/memory.md](./design/memory.md)                                               | 记忆模块（短期压缩/长期记忆 16 API + 4 工具/作用域/复核队列/Provider 扩展点）                            | Lead       | 记忆契约或实现变化时       |
| [docs/design/notifications.md](./design/notifications.md)                                 | 站内通知持久化（notifications 表/sweeper 投影/游标分页/SSE 回放）                                        | Lead       | 通知契约变化时             |
| [docs/design/alerting.md](./design/alerting.md)                                           | 主动告警（阈值规则/alerts 表/内部读取端点/配置）                                                         | Lead       | 告警规则或阈值变化时       |
| [docs/design/composer-context-and-commands.md](./design/composer-context-and-commands.md) | 输入区 @ 上下文引用与 / 命令设计（交互规则/前端模块/后端 context_refs 契约/分期）                        | Lead       | 交互或引用契约变化时       |
| [docs/design/tool-execution.md](./design/tool-execution.md)                               | 工具执行面设计（exec：契约/审批/截断/审计，含 todo 分期与对话内写操作确认）                              | Lead       | 执行面契约变化时           |
| [docs/design/web-search.md](./design/web-search.md)                                       | web_search 工具契约（目录描述/结果信封/tavily·brave 适配/出口校验/错误码）                               | Lead       | 搜索契约或提供方变化时     |
| [docs/design/background-jobs.md](./design/background-jobs.md)                             | 后台任务工具契约（job_start·job_output·job_kill/沙箱作业目录/元数据表/lazy 超时）                        | Lead       | 后台任务语义变化时         |
| [docs/design/eval-and-cost-dashboard.md](./design/eval-and-cost-dashboard.md)             | agent-orchestrator 单服务 eval harness + 平台成本汇总 API + 管理台成本页签                               | Lead       | 单服务评测或成本口径变化时 |
| [docs/design/agent-eval-platform.md](./design/agent-eval-platform.md)                     | 全仓统一 Agent 评测平台（数据集/adapter/grader/基线门禁/报告；当前阶段与后续路线）                       | Lead       | 评测契约或平台进度变化时   |
| [docs/design/interaction-closure.md](./design/interaction-closure.md)                     | 交互原地闭环（消息重生成/编辑重发 + 会话内计划编辑 + 代码高亮 + 错误边界）                               | Lead       | 消息重写语义变化时         |
| [docs/design/code-execution.md](./design/code-execution.md)                               | 代码执行面设计（run_code：双工具边界/契约/执行路径/审批/审计）                                           | Lead       | 代码执行契约变化时         |
| [docs/design/event-taxonomy.md](./design/event-taxonomy.md)                               | 事件分类学契约（thread/turn/item + plan 一等 item）                                                      | Lead       | 事件 kind/相位变化时       |
| [docs/design/subagents.md](./design/subagents.md)                                         | 子代理委派（run 树/spawn_subagent/异步等待/过程项 kind=subagent/用量投影）                               | Lead       | 子代理契约变化时           |
| [docs/design/langfuse-observability.md](./design/langfuse-observability.md)               | Langfuse 观测接入（纯 OTel 写入/属性映射/span 模型/自托管 compose 观测 profile）                         | Lead       | 观测栈变化时               |
| [docs/design/model-routing.md](./design/model-routing.md)                                 | 模型路由契约（选择/fallback/结构化输出/多模态）                                                          | Lead       | 模型路由契约变化时         |
| [docs/design/connector.md](./design/connector.md)                                         | 连接器平台（OAuth 与静态令牌/凭证托管/内置 GitHub provider/Notion 走 MCP/`/connectors` 为 MCP 唯一入口） | Lead       | 连接器契约或实施进度变化时 |
| [docs/design/persistent-shell.md](./design/persistent-shell.md)                           | 持久 shell 的跨实例归属与接管（shell_sessions 表/所有者租约/原子认领/provider 重连/孤儿回收）            | Lead       | 会话归属或接管语义变化时   |
| [docs/design/blog.md](./design/blog.md)                                                   | 学习博客设计（apps/blog SSR/ISR + blog-service + 网关代理与 MCP）                                        | Lead       | 博客或评论边界变化时       |
| [docs/research/connector/](./research/connector/)                                         | 连接器调研（WorkBuddy 对标/主流方案/飞书与 Notion 接入；外部事实截至 2026-11-03）                        | Lead       | 调研结论变化时             |
| [apps/\*/README.md](../apps/)                                                             | 应用运行说明                                                                                             | 应用 owner | 应用行为变化时             |
| [.github/PULL_REQUEST_TEMPLATE.md](../.github/PULL_REQUEST_TEMPLATE.md)                   | PR 模板                                                                                                  | Lead       | 流程变化时                 |

## 过期文档（已删除，见 git 历史）

> 2026-12-02 起执行「归档即删」：被取代的旧文档不再在仓库留副本，取回用 `git log -- <path>`。
> 删除前必须把仍成立的待办迁进 [roadmap.md](./roadmap.md) 的「活跃」，见 playbook §12.3。

| 已删除文档                               | 原角色                                            | 取代者                                                                       |
| ---------------------------------------- | ------------------------------------------------- | ---------------------------------------------------------------------------- |
| architecture-v2.md（2026-10）            | 架构 v2（决策版 2026-10-18，现行架构的基底）      | [architecture.md](./architecture.md)                                         |
| feature-gap.md / tasks-m0*.md（2026-10） | 旧差距分析与 M0 任务清单                          | [roadmap.md](./roadmap.md) + [architecture.md](./architecture.md)            |
| gap-2026-10/（14 篇）                    | 2026-10 能力缺口池（市场矩阵与逐条审计）          | [roadmap.md](./roadmap.md)                                                   |
| gap-2026-11/（2 篇）                     | 2026-11-09 缺口复核（基线 8576485）               | [roadmap.md](./roadmap.md)                                                   |
| serverless-deployment.md                 | serverless 平台横向对比（Cloud Run 首选结论已废） | [design/hybrid-deployment.md](./design/hybrid-deployment.md)                 |
| tenancy-to-account.md                    | tenant → account 改造记录（2026-11-05 完成）      | [design/admin-plane.md](./design/admin-plane.md) + [AGENTS.md](../AGENTS.md) |

## 单一真源约定

- 部署形态与平台选型（当前：Vercel + 应用机 Compose + 基础设施机 PG/Redis/sandboxd） → [architecture.md](./architecture.md) ADR-012 + [design/hybrid-deployment.md](./design/hybrid-deployment.md)（落地）
- 架构/选型 → [architecture.md](./architecture.md)（唯一）
- 未完成计划与事项状态 → [roadmap.md](./roadmap.md)（唯一）
- 重构执行状态 → [refactoring/roadmap.md](./refactoring/roadmap.md)（W0–W6 收口档案）
- 本地跑起来 → [local-dev.md](./local-dev.md)（唯一）
- 可观测规范 → [observability.md](./observability.md)（唯一）
- 安全扫描口径与漏洞豁免 → [security.md](./security.md)（唯一）
- 发版与回滚 → [release.md](./release.md)（唯一）
- LLM/agent trace 接入细节（Langfuse 属性、span 模型、自托管栈） → [design/langfuse-observability.md](./design/langfuse-observability.md)
- BYOK 契约（存储/解析/回退/KMS） → [design/byok.md](./design/byok.md)（唯一）
- 成本计价与用量金额口径 → [design/cost-attribution.md](./design/cost-attribution.md)（唯一）
- 用量投递可靠性（outbox 至少一次 / event_id 幂等） → [design/usage-delivery.md](./design/usage-delivery.md)（唯一）
- MCP 出站安全（SSRF 校验 / 白名单 / 降级可见） → [design/mcp-security.md](./design/mcp-security.md)（唯一）
- 限流后端（进程内回退 / Redis 固定窗口 / fail-open） → [design/rate-limiting.md](./design/rate-limiting.md)（唯一）
- 管理面 RBAC 与审计（角色判定 / 管理 API / audit_logs） → [design/admin-plane.md](./design/admin-plane.md)（唯一）
- 工具策略引擎（参数级规则 / 会话授权 / 三档授权） → [design/tool-policy.md](./design/tool-policy.md)（唯一）
- 应用级 hooks（PreToolUse/PostToolUse/SessionStart/SessionEnd/PreCompact） → [design/hooks.md](./design/hooks.md)（唯一）
- 恢复语义（run 墙钟超时 / 优先级 / 检查点 / rewind / fork / 崩溃续跑 / 取消边界 / 回退副作用台账 / 停服超时兜底） → [design/recovery.md](./design/recovery.md)（唯一）
- MCP 协议双栈（2025-03-26 / 2026-07-28 分流、server/discover、客户端协商） → [design/mcp-dual-stack.md](./design/mcp-dual-stack.md)（唯一）
- 事件分类学（thread/turn/item、plan 一等 item、`/items` 投影） → [design/event-taxonomy.md](./design/event-taxonomy.md)（唯一）
- 输入区 @ 上下文与 / 命令（交互规则 / context_refs 契约 / 分期） → [design/composer-context-and-commands.md](./design/composer-context-and-commands.md)（唯一）
- 公网搜索工具（web_search 契约 / 提供方适配 / 出口校验） → [design/web-search.md](./design/web-search.md)（唯一）
- 后台任务工具（job_start/job_output/job_kill / 沙箱作业目录 / lazy 超时） → [design/background-jobs.md](./design/background-jobs.md)（唯一）
- 持久 shell 的跨实例归属（归属表 / 所有者租约 / 原子认领 / 接管与孤儿回收） → [design/persistent-shell.md](./design/persistent-shell.md)（唯一）
- 子代理委派契约（run 树/工具面/生命周期/用量） → [design/subagents.md](./design/subagents.md)（唯一）
- 模型路由契约（per-run 选择/fallback/结构化输出/多模态） → [design/model-routing.md](./design/model-routing.md)（唯一）
- 记忆模块（短期压缩 / 长期记忆 / 作用域 / 复核队列） → [design/memory.md](./design/memory.md)（唯一）
- 站内通知（notifications 表 / 未读态 / SSE 回放） → [design/notifications.md](./design/notifications.md)（唯一）
- 主动告警（阈值规则 / alerts 表 / 读取端点） → [design/alerting.md](./design/alerting.md)（唯一）
- 单服务 eval harness 与平台成本看板（AO 用例/断言/基线 / 成本聚合口径） → [design/eval-and-cost-dashboard.md](./design/eval-and-cost-dashboard.md)（唯一）
- 全仓统一评测平台（数据集/adapter/grader/基线门禁/报告/路线） → [design/agent-eval-platform.md](./design/agent-eval-platform.md)（唯一）
- 消息重写与交互闭环（重生成/编辑重发的最后一轮语义 / 计划编辑 / 高亮 / 错误边界） → [design/interaction-closure.md](./design/interaction-closure.md)（唯一）
- 过期文档原位置见 git 历史；仍成立的待办一律在 [roadmap.md](./roadmap.md)
- 每波重构结束时检查一次是否存在「双真源」（playbook §12.3）
