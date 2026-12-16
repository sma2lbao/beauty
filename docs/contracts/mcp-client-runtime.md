# MCP 出站 Client：connector-service 执行面

> 状态：连接器服务已承载出站 MCP 连接、OAuth、工具目录与执行；`agent-orchestrator`
> 通过 `AGENT_ORCHESTRATOR__MCP_RUNTIME_BACKEND=connector`（或 `auto` + 内部密钥）
> 把 HTTP MCP 的协议执行转到 connector-service。stdio 仍由 workspace-service 沙箱承载。

## 1. 角色边界

- **agent-orchestrator（Host）**：账号开关、工具选择、风险分级、审批与模型装配。
- **connector-service**：MCP 连接注册表、OAuth 客户端与 token、刷新、出站协议执行、
  SSRF 校验、工具目录。
- **mcp-service**：公开入站 MCP Server（外部 Host 调 `/mcp/{provider}`）。
- **tool-service / workspace-service**：工具目录执行与 stdio 沙箱，不由 connector-service
  直接拉起子进程。

## 2. connector-service 能力

- 连接表 `mcp_connections` 与授权表 `mcp_connection_auth`；
- 用户侧 `/v1/mcp/servers` CRUD、测试连接、OAuth 发起/回调/解除；
- OAuth：RFC 9728 PRM 发现、AS 元数据、DCR、PKCE S256、`resource` 参数、
  access/refresh token 加密存储与刷新单飞；
- 协议：官方 MCP Python SDK 2.3.x，Streamable HTTP，`auto` / `2025-03-26` /
  `2026-07-28`；
- 结果标准化：`is_error`、`text`、`structured_content`、`content_blocks`；
- 出站校验：拒绝私网/回环/链路本地/元数据地址，白名单
  `CONNECTOR__MCP_ALLOWED_HOSTS`。

## 3. 内部调用契约

内部端点使用 `X-Internal-Secret`；运行时不访问账号表，凭证由调用方按请求携带：

```http
POST /v1/internal/mcp/runtime/list-tools
{"target":{"url":"https://mcp.example/mcp","token":"...","protocol_version":"auto","timeout_seconds":10}}
```

```http
POST /v1/internal/mcp/runtime/call
{"target":{"url":"https://mcp.example/mcp","token":"..."},"tool":"search","arguments":{}}
```

账号绑定连接目录与执行：

- `GET /v1/internal/mcp/tools`：返回启用连接的 namespaced 工具描述；
- `POST /v1/internal/mcp/connections/{id}/execute`：执行指定连接上的工具。

## 4. 安全与不变量

- token/client_secret 只存密文；读端从不返回明文；
- MCP 目标 URL 必须在每个新连接建立前通过出站校验；
- 401 映射为 `connector.mcp_auth_required`，控制面负责刷新并重试一次；
- 工具调用默认不因网络错误自动重试，避免副作用重复；
- Host 的工具风险与审批策略仍在 agent-orchestrator，不随协议执行下移。

## 5. 迁移说明

connector-service 的 `/v1/mcp/servers` 已与 orchestrator 的旧 `/api/v1/mcp/servers`
契约对齐；当前灰度通过 `AGENT_ORCHESTRATOR__MCP_RUNTIME_BACKEND` 控制 HTTP 协议执行。
连接表与浏览器 OAuth 控制面的最终切换需要同时迁移工具装配与前端数据源，避免两套
注册表并存时出现 server id 不一致。
