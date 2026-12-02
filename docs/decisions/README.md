# 架构决策记录（ADR）

> 一个决策一条。ADR 记录**当时的权衡**，不随实现演进改写；实现细节进 `contracts/`，历史进 git。

## 何时加一条 ADR

满足任一条就该写：

- 选了一个方案、明确放弃了另一个（且理由不会写在代码里）；
- 引入/移除一个外部依赖或基础设施组件；
- 定了一条**跨服务的约束**（谁都不能违反的那种）；
- 之前否掉过、现在要重新评估。

**不该写**：单服务内部的实现选择（那是 code review 的事）、能被代码表达的结构（那是类型/测试的事）。

## 格式

```md
# ADR-NNN: <一句话决策>

- 状态：提议 / 采用 / 被 ADR-MMM 取代 / 暂缓
- 日期：YYYY-MM-DD

## 背景

约束是什么、为什么现在要定。

## 选项

| 选项 | 优点 | 缺点 |
| ---- | ---- | ---- |

## 结论

选哪个，为什么。

## 后果

接受了什么代价、留下了什么债、什么条件下应该重新评估。
```

## 现行决策索引

> 完整表格见 [architecture.md §1](../architecture.md)；这里是按主题的索引，决策正文随该节维护。

| 编号 | 决策                                                        | 状态 |
| ---- | ----------------------------------------------------------- | ---- |
| 001  | Vite SPA + Next.js 独立静态官网                             | 采用 |
| 002  | 静态 SPA + FastAPI 网关 + 容器 runtime（10 个 Python 服务） | 采用 |
| 003  | 长任务用 Postgres job 表 + worker（不引 Temporal/Inngest）  | 采用 |
| 004  | Sandbox 用 microsandbox provider（+ sandboxd 生产）         | 采用 |
| 005  | 数据：自建 PG + 自建 Redis；对象存储已切 COS                | 采用 |
| 006  | 身份：自建 account-service（不用托管 IdP）                  | 采用 |
| 007  | API 网关 httpOnly Cookie + 短时 JWT                         | 采用 |
| 008  | 计费：usage ledger + Free 配额 + BYOK（Stripe 暂缓）        | 采用 |
| 009  | MCP Server + Client                                         | 采用 |
| 010  | Tool Registry + Skill + Workspace 类型                      | 采用 |
| 011  | 内网/离线部署可启动                                         | 暂缓 |
| 012  | 部署主线：Vercel + 腾讯云应用机 + 同 VPC 基础设施机         | 采用 |

## 迁移说明

ADR 正文目前维护在 [architecture.md §1](../architecture.md) 的表格里（每条一句话结论 + 关键后果）。当某条决策需要展开写权衡时，在 `decisions/` 下新建 `NNN-<slug>.md` 并在上表补链接；表格行保留一句话摘要，不重复正文。
