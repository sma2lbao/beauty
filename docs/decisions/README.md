# 架构决策记录（ADR）

> **本文件是 ADR 的唯一真源。** 一个决策一条记录，写的是**当时的权衡**，不随实现演进改写；
> 实现细节进 [`contracts/`](../contracts/)，历史进 `CHANGELOG.md` 与 git。

## 现行决策

| ADR | 决策                                                                                           | 状态                       | 说明                                                                                                                        |
| --- | ---------------------------------------------------------------------------------------------- | -------------------------- | --------------------------------------------------------------------------------------------------------------------------- |
| 001 | Vite SPA + Next.js 独立静态官网                                                                | ✅ 采用                    | SPA 静态托管；官网 Next.js 静态导出（Vercel）                                                                               |
| 002 | 静态 SPA + FastAPI 网关 + 容器 runtime                                                         | ✅ 采用                    | 十个 Python 服务（九业务 + API 网关）；统一镜像 `deploy/docker/python-service.Dockerfile` + `deploy/docker-compose.yml`     |
| 003 | 长任务用 Postgres job 表 + worker                                                              | ✅ 采用                    | 不引入 Temporal/Inngest；复用 outbox 与 checkpointer                                                                        |
| 004 | Sandbox 用 microsandbox provider                                                               | ✅ 采用（生产用 sandboxd） | provider 可插拔；生产 `SANDBOX_PROVIDER=sandboxd`（gVisor + Docker），e2b 为备选                                            |
| 005 | 数据：自建 PG + 自建 Redis；对象存储                                                           | ✅ 采用（COS 已切）        | 本地默认 compose Postgres；生产交付物走腾讯云 COS（2026-11-22）；Redis 限流已接                                             |
| 006 | 身份：自建 account-service（不用托管 IdP）                                                     | ✅ 采用                    | GitHub 社交登录已接入（Google 入口隐藏）；前端鉴权 token/session 两模式                                                     |
| 007 | API 网关 httpOnly Cookie + 短时 JWT                                                            | ✅ 采用                    | 防 XSS、收敛跨域；API Key 场景除外                                                                                          |
| 008 | 计费：usage ledger + Free 配额 + BYOK                                                          | ✅ 采用（Stripe 暂缓）     | 订阅/发票/税后续再接；BYOK 按账号解析、失败回退平台 key，见 [byok.md](../contracts/byok.md)                                 |
| 009 | MCP Server + Client                                                                            | ✅ 采用                    | 开放平台核心；协议双栈见 [mcp-dual-stack.md](../contracts/mcp-dual-stack.md)                                                |
| 010 | Tool Registry + Skill + Workspace 类型                                                         | ✅ 采用                    | coding/办公共用运行时；工具目录见 [reference/tool-catalog.md](../reference/tool-catalog.md)                                 |
| 011 | 内网/离线部署可启动                                                                            | ⏸ 暂缓                     | 当前只要求本地启动；方案见 [architecture.md §10.3](../architecture.md)，恢复时再实施                                        |
| 012 | 部署主线：Vercel 静态层 + 腾讯云应用机（首尔）Compose + 同 VPC 基础设施机（PG/Redis/sandboxd） | ✅ 采用                    | 2026-11-11 定稿、2026-11-21 改双机；落地见 [hybrid-deployment.md](../operations/hybrid-deployment.md)；Cloud Run/Fly 为备选 |
| 013 | 对话与任务共用工具执行内核，保留两种执行档                                                     | ✅ 采用                    | 单状态机暂不做；见 [013-chat-run-kernel.md](./013-chat-run-kernel.md)                                                       |

## 何时加一条 ADR

满足任一条就该写：

- 选了一个方案、明确放弃了另一个（且理由不会写在代码里）；
- 引入或移除一个外部依赖、基础设施组件；
- 定了一条**跨服务的约束**（谁都不能违反的那种）；
- 之前否掉过、现在要重新评估。

**不该写**：单服务内部的实现选择（那是 code review 的事）、能被类型或测试表达的结构。

## 单条 ADR 的格式

当某条决策需要展开写权衡时，在本目录下新建 `NNN-<slug>.md`，并在上表补链接；表格行只留一句话摘要，不重复正文。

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

## 与架构文档的分工

- **本文件**：为什么这样选（决策与权衡）；
- [architecture.md](../architecture.md)：选完之后系统长什么样（拓扑、服务边界、数据流）；
- [contracts/](../contracts/)：每个机制的契约细节。
