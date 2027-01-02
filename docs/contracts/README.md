# 契约

> 每个机制一份，写「**现在是什么**」：状态机、不变量、错误码、边界与残余风险。
> **不写**：落地位置、实施进度、实测数字、历史决策（那些去 [operations/](../operations/) 与 git）。

## 索引

| 文档                                                                   | 负责的机制                                                                    |
| ---------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| [tool-service.md](./tool-service.md)                                   | 内置工具服务：catalog 结构、执行面、审计、幂等预留                            |
| [browser-tool.md](./browser-tool.md)                                   | 浏览器工具（草案）：工具面、快照、风险分级、live view、残余                   |
| [tool-execution.md](./tool-execution.md)                               | `exec` 工具：契约、审批链、截断、与 `run_code` 的分工                         |
| [turn-execution.md](./turn-execution.md)                               | 对话轮与任务执行内核：两档边界、判定/执行顺序、过程项快照                     |
| [code-execution.md](./code-execution.md)                               | `run_code` 工具：stdin 直传语义、风险档、部署前提                             |
| [tool-policy.md](./tool-policy.md)                                     | 参数级审批规则、once/session/always 三档授权                                  |
| [web-search.md](./web-search.md)                                       | `web_search`：结果信封、提供方适配、出口校验、错误码                          |
| [background-jobs.md](./background-jobs.md)                             | `job_start`/`job_output`/`job_kill`：作业目录、元数据、惰性超时               |
| [persistent-shell.md](./persistent-shell.md)                           | 持久 shell 的跨实例归属：租约、原子认领、接管、孤儿回收                       |
| [recovery.md](./recovery.md)                                           | 恢复语义：超时、优先级、检查点、rewind/fork、崩溃续跑、取消边界、副作用台账   |
| [workspace-deliverables.md](./workspace-deliverables.md)               | 工作区持久化与交付物（草案）：变更回收、验收门禁、会话快照、大仓 Git 分层恢复 |
| [subagents.md](./subagents.md)                                         | 子代理：run 树、`spawn_subagent`、异步等待与唤醒、用量投影                    |
| [event-taxonomy.md](./event-taxonomy.md)                               | 事件分类学：thread/turn/item、plan 版本化、`/items` 投影                      |
| [hooks.md](./hooks.md)                                                 | 应用级 hooks：五挂点、命令协议、失败语义                                      |
| [model-routing.md](./model-routing.md)                                 | 模型路由：per-run 选择、fallback chain、结构化输出、多模态                    |
| [context-engineering.md](./context-engineering.md)                     | 上下文管线：压缩、offload、SKILL.md 渐进、AGENTS.md 注入                      |
| [memory.md](./memory.md)                                               | 记忆：短期压缩、长期记忆、作用域、复核队列、Provider 扩展点                   |
| [composer-context-and-commands.md](./composer-context-and-commands.md) | 输入区：@ 引用、/ 命令、`context_refs` 契约                                   |
| [mcp-dual-stack.md](./mcp-dual-stack.md)                               | MCP 双栈：2025-03-26 与 2026-07-28 分流、server/discover、自动协商            |
| [mcp-security.md](./mcp-security.md)                                   | MCP 出站安全：SSRF 校验、白名单、降级可见                                     |
| [sandbox-egress.md](./sandbox-egress.md)                               | 沙箱出网（草案）：网络策略、凭据代理、审计与计量                              |
| [git-checkout.md](./git-checkout.md)                                   | 沙箱 Git 仓库拉取（v1）：宿主机 mirror、凭据边界、绑定与恢复                  |
| [connector.md](./connector.md)                                         | 连接器平台：OAuth/静态令牌、凭证托管、刷新单飞、内置 GitHub                   |
| [byok.md](./byok.md)                                                   | BYOK：信任边界、解析与回退、信封 v2 与 KMS、轮换                              |
| [cost-attribution.md](./cost-attribution.md)                           | 成本归因：网关价目表单源、缓存价、未计价语义、`billing_source`                |
| [usage-delivery.md](./usage-delivery.md)                               | 用量投递：outbox 至少一次、`event_id` 幂等                                    |
| [conversation-stats.md](./conversation-stats.md)                       | 会话统计：TTFT/TPS 口径、SSE `stats` 帧、上下文分项、持久化与聚合接口         |
| [admin-plane.md](./admin-plane.md)                                     | 管理面：角色源、管理 API、append-only 审计                                    |
| [interaction-closure.md](./interaction-closure.md)                     | 交互闭环：重生成/编辑重发、计划编辑、代码高亮、错误边界                       |
| [notifications.md](./notifications.md)                                 | 站内通知：投影表、sweeper、游标分页、SSE 回放                                 |
| [automations.md](./automations.md)                                     | 自动化任务（草案）：多触发器、事件信封、API 触发、幂等、预算与限流            |
| [agent-eval-platform.md](./agent-eval-platform.md)                     | 统一评测平台：数据集、adapter/grader、基线门禁、报告                          |
| [eval-and-cost-dashboard.md](./eval-and-cost-dashboard.md)             | AO 单服务 eval harness + 平台成本看板                                         |
| [knowledge.md](./knowledge.md)                                         | 文档知识库：入库/分块/嵌入、三种检索模式、RRF 与重排降级                      |
| [blog.md](./blog.md)                                                   | 学习博客：SSR/ISR、blog-service、网关代理与博客 MCP                           |

## 写作要求

1. **开头必须有状态行**：`> 状态：已落地（日期）`、`> 状态：部分落地（哪些已落，哪些没有）` 或 `> 状态：草案（未落地）`。草案只作评审基线，不得作为已实现能力引用；读者据此判断能不能依赖本文。
2. **只写现状**。不要写「落地位置见 §11」「实测 452 passed」「P1-A 已于某日落地」——这些是历史，进 `CHANGELOG` 与 git。
3. **不写行号**。定位用符号名（`catalog/registry.py` 的 `TOOLS`），`check-doc-drift.cjs` 会拦。
4. **残余风险必须写**。一节「残余」比十段「已完成」有用。
5. **工具/配置/端点的事实不要抄**。那些由 [reference/](../reference/) 生成，契约里只写语义与边界。
