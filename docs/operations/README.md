# 运维

> 怎么部署、怎么观测、怎么发版、怎么排障。**不写**产品设计与机制契约（那些在 [contracts/](../contracts/)）。

## 索引

| 文档                                                     | 用途                                                                                    |
| -------------------------------------------------------- | --------------------------------------------------------------------------------------- |
| [hybrid-deployment.md](./hybrid-deployment.md)           | **当前部署主线**：Vercel + 腾讯云应用机（首尔）+ 同 VPC 基础设施机（PG/Redis/sandboxd） |
| [github-cd.md](./github-cd.md)                           | 自动部署：CI 绿唯一触发、镜像推送、强制命令 SSH、迁移纪律与自动回滚                     |
| [cd-env-management.md](./cd-env-management.md)           | 部署环境变量：分层文件、归属清单、最小注入、密钥生命周期                                |
| [observability.md](./observability.md)                   | 日志/指标/追踪约定（可观测性契约）                                                      |
| [grafana-cloud-logs.md](./grafana-cloud-logs.md)         | 生产日志外送：Alloy 采集 stdout → Grafana Cloud Loki（Free）                            |
| [langfuse-observability.md](./langfuse-observability.md) | Langfuse 接入：span 模型、属性映射、自托管观测档                                        |
| [alerting.md](./alerting.md)                             | 主动告警：阈值规则、alerts 表、内部读取端点                                             |
| [rate-limiting.md](./rate-limiting.md)                   | 限流后端：进程内回退 / Redis 固定窗口 / fail-open                                       |
| [security.md](./security.md)                             | 安全策略与漏洞处置：扫描口径、允许清单、依赖自动更新                                    |
| [release.md](./release.md)                               | 发布流程：版本策略、发版步骤、回滚、收口 checklist                                      |

## 相关

- 配置项的完整清单（含默认值）：[reference/config-catalog.md](../reference/config-catalog.md)（生成物）
- 每个服务的端点：[reference/api-endpoints.md](../reference/api-endpoints.md)（生成物）
- 迁移清单：[reference/migrations.md](../reference/migrations.md)（生成物）
- 本地环境：[local-dev.md](../local-dev.md)
