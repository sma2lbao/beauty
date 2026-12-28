# 文档索引

> 本文件是 `docs/` 的唯一入口。先按「你要做什么」选一类，再进具体页面。
> 文档分五类：**生成物**（机器产出，禁止手改）、**契约**（现在是什么）、**指南**（怎么做）、**运维**（怎么部署与排障）、**决策**（为什么这样选）。
> 过期文档直接删除、git 历史即归档（playbook §12.3）；仍成立的待办一律进 [roadmap.md](./roadmap.md)。

## 我想要……

| 我想做的事                                          | 看哪里                                                                 |
| --------------------------------------------------- | ---------------------------------------------------------------------- |
| 搞清系统怎么运转                                    | [architecture.md](./architecture.md)（行为：服务地图/数据流/ADR 摘要） |
| 查某个工具的 schema、某个配置项、某个端点、某条迁移 | [reference/](./reference/)（生成物，永远与代码一致）                   |
| 本地把项目跑起来                                    | [local-dev.md](./local-dev.md)                                         |
| 部署、发版、观测、安全、排障                        | [operations/](./operations/)                                           |
| 改某个机制前先看它的契约                            | [contracts/](./contracts/)                                             |
| 加一个服务 / 工具 / 迁移                            | [guides/](./guides/)                                                   |
| 知道某个决策为什么这么定                            | [decisions/](./decisions/)                                             |
| 看还剩什么没做                                      | [roadmap.md](./roadmap.md)                                             |
| 看重构流程与门禁规范                                | [refactoring-playbook.md](./refactoring-playbook.md)                   |
| 看外部产品/协议调研（事实截至调研日）               | [research/connector/](./research/connector/)                           |

## 生成物（`reference/`，禁止手改）

> 由 `python scripts/gen-docs.py` 从源码生成；`scripts/checks/docs.mjs` 校验新鲜度，手改会被 CI 打回。

| 页面                                                         | 内容                                          | 数据源                                      |
| ------------------------------------------------------------ | --------------------------------------------- | ------------------------------------------- |
| [reference/tool-catalog.md](./reference/tool-catalog.md)     | 工具目录：名称、风险档、执行方式、参数 schema | `tool_service/services/catalog/` 的 `TOOLS` |
| [reference/config-catalog.md](./reference/config-catalog.md) | 全部配置项：字段、类型、默认值、环境变量前缀  | 各服务与共享库的 `core/config.py`           |
| [reference/api-endpoints.md](./reference/api-endpoints.md)   | HTTP 端点：方法 + 路径                        | 各服务 `create_app().openapi()`             |
| [reference/migrations.md](./reference/migrations.md)         | 数据库迁移清单                                | 各服务 `migrations/versions/`               |

## 契约（`contracts/`，单一真源）

> 写「现在是什么」：状态机、不变量、错误码、边界与残余风险。**不写**落地位置、实施记录、实测数字。

| 域           | 契约文档                                                                                                                                                                                                                             |
| ------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 工具执行     | [tool-service.md](./contracts/tool-service.md)、[tool-execution.md](./contracts/tool-execution.md)、[code-execution.md](./contracts/code-execution.md)、[tool-policy.md](./contracts/tool-policy.md)                                 |
| 工具能力     | [web-search.md](./contracts/web-search.md)、[background-jobs.md](./contracts/background-jobs.md)、[persistent-shell.md](./contracts/persistent-shell.md)                                                                             |
| 编排与恢复   | [recovery.md](./contracts/recovery.md)、[subagents.md](./contracts/subagents.md)、[event-taxonomy.md](./contracts/event-taxonomy.md)、[hooks.md](./contracts/hooks.md)                                                               |
| 模型与上下文 | [model-routing.md](./contracts/model-routing.md)、[context-engineering.md](./contracts/context-engineering.md)、[memory.md](./contracts/memory.md)、[composer-context-and-commands.md](./contracts/composer-context-and-commands.md) |
| MCP 与连接器 | [mcp-dual-stack.md](./contracts/mcp-dual-stack.md)、[mcp-security.md](./contracts/mcp-security.md)、[connector.md](./contracts/connector.md)                                                                                         |
| 账号与计费   | [byok.md](./contracts/byok.md)、[cost-attribution.md](./contracts/cost-attribution.md)、[usage-delivery.md](./contracts/usage-delivery.md)、[admin-plane.md](./contracts/admin-plane.md)                                             |
| 交互与通知   | [interaction-closure.md](./contracts/interaction-closure.md)、[notifications.md](./contracts/notifications.md)                                                                                                                       |
| 评测         | [agent-eval-platform.md](./contracts/agent-eval-platform.md)、[eval-and-cost-dashboard.md](./contracts/eval-and-cost-dashboard.md)                                                                                                   |
| 知识库       | [knowledge.md](./contracts/knowledge.md)                                                                                                                                                                                             |
| 博客         | [blog.md](./contracts/blog.md)                                                                                                                                                                                                       |

## 运维（`operations/`）

| 页面                                                                | 内容                                                                  |
| ------------------------------------------------------------------- | --------------------------------------------------------------------- |
| [hybrid-deployment.md](./operations/hybrid-deployment.md)           | **当前部署主线**：Vercel + 腾讯云应用机 + 同 VPC 基础设施机           |
| [github-cd.md](./operations/github-cd.md)                           | 自动部署：CI 绿触发、镜像推送、强制命令 SSH、迁移与回滚               |
| [cd-env-management.md](./operations/cd-env-management.md)           | 部署环境变量：分层文件、归属清单、密钥生命周期                        |
| [observability.md](./operations/observability.md)                   | 日志/指标/追踪约定（可观测性契约）                                    |
| [grafana-cloud-logs.md](./operations/grafana-cloud-logs.md)         | 生产日志外送：Alloy 采集 stdout → Grafana Cloud Loki（Free）          |
| [grafana-cloud-metrics.md](./operations/grafana-cloud-metrics.md)   | 生产指标外送：Alloy 抓 `/internal/metrics` → Grafana Cloud Prometheus |
| [langfuse-observability.md](./operations/langfuse-observability.md) | Langfuse 接入：span 模型、属性映射、自托管栈                          |
| [alerting.md](./operations/alerting.md)                             | 主动告警：阈值规则、alerts 表、读取端点                               |
| [rate-limiting.md](./operations/rate-limiting.md)                   | 限流后端：进程内回退 / Redis 固定窗口 / fail-open                     |
| [security.md](./operations/security.md)                             | 安全策略与漏洞处置：扫描口径、允许清单                                |
| [release.md](./operations/release.md)                               | 发布流程：版本策略、发版步骤、回滚                                    |

## 指南（`guides/`）

| 页面                                              | 内容                                                         |
| ------------------------------------------------- | ------------------------------------------------------------ |
| [add-a-service.md](./guides/add-a-service.md)     | 新增一个 Python 服务：workspace 登记、装配、迁移、测试、文档 |
| [add-a-tool.md](./guides/add-a-tool.md)           | 新增一个内置工具：描述符、执行器、审批、审计、目录刷新       |
| [add-a-migration.md](./guides/add-a-migration.md) | 新增一次数据库迁移：生成、校验、CI 行为                      |

## 决策（`decisions/`）

| 页面                                         | 内容               |
| -------------------------------------------- | ------------------ |
| [decisions/README.md](./decisions/README.md) | ADR 索引与写作规范 |

## 重构档案（`refactoring/`）

> W0–W6 已全部收口，本目录是收官档案，不再更新。

| 页面                                                     | 内容                                    |
| -------------------------------------------------------- | --------------------------------------- |
| [refactoring/roadmap.md](./refactoring/roadmap.md)       | 波次路线图与执行状态（R-01..R-54 索引） |
| [refactoring/baseline.md](./refactoring/baseline.md)     | 各波立项实测基线                        |
| [refactoring/rfc/](./refactoring/rfc/)                   | 单项重构 RFC（立项时冻结）              |
| [refactoring/verification/](./refactoring/verification/) | 每波验证报告                            |
| [refactoring/retro/](./refactoring/retro/)               | 每波复盘                                |

## 单一真源约定

- 架构与选型 → [architecture.md](./architecture.md)（唯一）
- 未完成计划与事项状态 → [roadmap.md](./roadmap.md)（唯一）
- 工具/配置/端点/迁移的事实 → [reference/](./reference/)（唯一，且由代码生成）
- 各机制的设计契约 → [contracts/](./contracts/)（每个机制一份）
- 部署形态与平台选型 → [operations/hybrid-deployment.md](./operations/hybrid-deployment.md) + [architecture.md](./architecture.md) ADR-012
- 本地跑起来 → [local-dev.md](./local-dev.md)（唯一）
- 可观测规范 → [operations/observability.md](./operations/observability.md)（唯一）
- 安全扫描与豁免 → [operations/security.md](./operations/security.md)（唯一）
- 发版与回滚 → [operations/release.md](./operations/release.md)（唯一）
- 代码侧每单元怎么用/怎么配 → 各自的 `README.md`；为什么这样设计 → `contracts/`。两者互链不互抄。
- 历史与变更 → `CHANGELOG.md` 与 git 历史，不进 `docs/`。

## 文档门禁

```sh
python scripts/gen-docs.py            # 刷新 docs/reference/
python scripts/gen-docs.py --check    # 只校验新鲜度（CI 同款）
node scripts/checks/docs.mjs            # prettier + 链接/锚点 + 事实漂移 + 生成物新鲜度 + 无行号锚点
```
