# MCP 出站 Client：connector-service 执行面

> 状态：HTTP MCP 的连接注册表、OAuth、token、工具目录与出站执行已归
> `connector-service`；Web 的 HTTP MCP 管理与预设一键连接调用
> `/api/connector/v1/mcp/*`，`agent-orchestrator` 通过内部目录装配 HTTP MCP
> 工具，`tool-service` 也把 MCP 工具并入统一工具目录。stdio MCP 仍由
> `agent-orchestrator` 管理并在 `workspace-service` 沙箱执行。

## 1. 角色边界

- **connector-service**：HTTP MCP 连接注册表、OAuth 客户端与 token、刷新单飞、
  出站协议执行、SSRF 校验、工具目录与预设（Notion）。
- **agent-orchestrator（Host）**：账号开关、工具选择、风险分级、模型装配与
  审批/确认；装配 HTTP MCP 工具时读取 connector-service 的连接目录，调用时
  经内部执行端点转发。stdio 连接仍归 Host 的本地注册表与沙箱池。
- **tool-service**：把 connector-service 的 GitHub 与 MCP 工具并入统一目录，
  执行按 `executor=connector` 转发；MCP 工具描述符携带 connection id 与工具名。
- **mcp-service**：公开入站 MCP Server（外部 Host 调 `/mcp/{provider}`）。
- **workspace-service**：为 stdio 沙箱提供进程与文件执行环境，不由
  connector-service 直接拉起子进程。

## 2. connector-service 能力

- 连接表 `mcp_connections` 与授权表 `mcp_connection_auth`；
- 用户侧 `/v1/mcp/servers` CRUD、测试连接、OAuth 发起/回调/解除；
- 预设 `/v1/mcp/presets` 清单与 `/v1/mcp/presets/{key}` 幂等创建 HTTP 连接；
- OAuth：RFC 9728 PRM 发现、AS 元数据、DCR、PKCE S256、`resource` 参数、
  access/refresh token 加密存储与刷新单飞；
- 协议：官方 MCP Python SDK 2.3.x，Streamable HTTP，`auto` / `2025-03-26` /
  `2026-07-28`；
- 结果标准化：`is_error`、`text`、`structured_content`、`content_blocks`；
- 出站校验：拒绝私网/回环/链路本地/元数据地址，白名单
  `CONNECTOR__MCP_ALLOWED_HOSTS`；OAuth 发现与 token endpoint 同样过地址校验；
- 工具调用默认不因网络错误自动重试；遇到 401 时强制刷新一次 OAuth token 并
  重试一次，静态 token 连接或无可用 refresh token 时按
  `connector.mcp_auth_required` 返回。

## 3. 内部调用契约

内部端点使用 `X-Internal-Secret` 与 `X-Account-Id`；运行时不访问账号表：

```http
GET /v1/internal/mcp/connections
```

返回账号内连接的元数据（`id`/`name`/`url`/`enabled`/`auto_approve`/
`tools_allowlist`/`tools`/`timeout_seconds` 等，不含任何明文凭证）。Host 用它
装配 MCP 工具并校验显式引用的 server id。

```http
GET /v1/internal/mcp/tools
```

返回已启用连接的工具目录项：`name`（`mcp__<server_slug>__<tool>`）、
`server_id`、`server_name`、`tool_name`、描述、schema、annotations、
`auto_approve`、`timeout_seconds` 与 `preset_read_only`。`tool-service` 负责把
它转成 `ToolDescriptor`；风险下限由 annotations → `preset_read_only` →
`auto_approve` 决定，最终审批策略仍在 Host。

```http
POST /v1/internal/mcp/connections/{id}/execute
{"tool":"search","arguments":{}}
```

返回工具信封 `{ok, data, text, connection_id}`（失败为 `{ok,false,error,connection_id}`）。

```http
POST /v1/internal/mcp/runtime/list-tools
{"target":{"url":"https://mcp.example/mcp","token":"...","protocol_version":"auto","timeout_seconds":10}}
```

```http
POST /v1/internal/mcp/runtime/call
{"target":{"url":"https://mcp.example/mcp","token":"..."},"tool":"search","arguments":{}}
```

后两个是无状态协议执行端点，凭证由调用方在请求体内携带，保留给内部调用方与
协议回归使用。

## 4. 安全与不变量

- token/client_secret 只存密文；读端从不返回明文；
- MCP 目标 URL 必须在每个新连接建立前通过出站校验；
- 401 由 connector-service 刷新 token 并重试一次，刷新不可用时返回
  `connector.mcp_auth_required` 并落 `last_status=auth_required`；
- 工具调用默认不因网络错误自动重试，避免副作用重复；
- Host 的工具风险与审批策略仍在 agent-orchestrator，不随协议执行下移；
- Web 只经 API 网关同源 `/api/connector/*` 访问 connector-service 的用户侧
  接口，OAuth 回调走 `/api/connector/v1/mcp/oauth/callback`。

## 5. 迁移状态与残余

HTTP MCP 的数据源与工具装配已完成切换：Web 的 HTTP 连接与预设走
connector-service，Host 只从 connector-service 读取 HTTP 连接目录，本地表
只装配 stdio；orchestrator 旧 HTTP 注册表、OAuth 客户端/回调和本地 HTTP
协议实现已删除，`mcp_server_auth` 表由 alembic 迁移删除。

历史数据迁移不提供仓库脚本：发布前由运维经 DBX/数据库控制台把旧
`mcp_servers`(transport=http) 与 `mcp_server_auth` 连接/授权行复制到
connector-service 的 `mcp_connections` / `mcp_connection_auth`（保留连接 id，
token/OAuth 密文按两端 `mcp_secret` 重新加密，tools_cache 规范化为
`input_schema`）；确认目标行存在后再执行 orchestrator 删除 `mcp_server_auth`
的 alembic 迁移。

残余：stdio MCP 的注册表、测试与沙箱执行仍在 agent-orchestrator（由
connector-service 调度 stdio 沙箱的进一步统一未做）。
