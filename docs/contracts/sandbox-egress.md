# 沙箱出网与凭据代理契约

> 状态：**部分落地（2026-12-07，2026-12-17 更新）**。已落地：`deny | allowlist | public` 策略模型与校验、策略持久化、sandboxd 策略下发与 fail-closed 能力门禁、内部判定端点 `/internal/egress/check`、`sandbox.egress` 审计与 sandboxd 事件拉取、`sandboxMs` 计量与汇总；sandboxd 侧 egress proxy / 本地判定由独立节点实现。**未落地**：出网配额、凭据代理/surrogate token。浏览器工具依赖本契约，见 [browser-tool.md](./browser-tool.md)。

## 0. 落地边界

- 本仓库负责**策略与判定**：创建时校验并持久化规则，并把归一化后的完整策略随创建请求下发给 sandboxd。
- **执行**在 sandboxd：sandboxd 与应用机可能不在同一内网，默认采用**创建时下发策略、sandboxd 本地判定**模型，不要求 sandboxd 反向访问 workspace-service；`WORKSPACE__SANDBOX_SANDBOXD_EGRESS_SUPPORTED=false`（默认）时 allowlist 创建直接 400，绝不退化成 `public`。
- `/internal/egress/check` 保留作可选判定入口：仅当部署上 sandboxd 能访问 workspace-service 内部地址（同内网）或用于测试/排障时使用，不是跨节点执行的前置条件。
- 凭据代理尚未落地：当前只保留契约语义，不接受真实 secret 注入。
- `sandboxMs` 以运行时为单位计量，销毁/过期/回收/重建四条路径写 append-only 事实。

## 1. 目标与非目标

**目标**：

- 把沙箱出网从「全禁 / 全放」改成**默认拒绝 + 按域名放行**；
- 让真实凭据不进入沙箱，由出网代理在边界处替换；
- 出网与凭据使用可审计、可计量、可限额。

**非目标**：

- 不做通用 TLS 中间人解密；不对加密流量做内容级 DLP；
- 不做终端级防火墙替代品；
- 不保证对恶意站点的内容安全，只保证“能连到哪里、用谁的凭据”可控。

## 2. 网络策略模型

```yaml
network: deny | allowlist | public
egress_policy:
  default: deny
  rules:
    - host: api.example.com # 精确域名
      ports: [443]
      decision: allow
    - host: '*.example.com' # 通配只匹配一级或多级子域，按实现声明
      ports: [443]
      decision: allow
    - host: metadata.internal # 私网/元数据即使显式写出也拒绝
      decision: deny
```

语义：

- `deny`：拒绝所有出站，包括 DNS（除非策略明确允许解析）。
- `public`：允许公网，但仍永久拒绝私网、回环、链路本地、保留、组播、CGNAT 与云元数据地址；语义与 [mcp-security.md](./mcp-security.md) 的出口校验一致。
- `allowlist`：默认拒绝，仅放行命中规则的目标；未命中返回 `sandbox.egress_denied`。
- 规则匹配以**解析后的目标**为准，不只看 URL 字面量；域名解析结果必须是公网地址，并在连接期间固定（DNS pinning），重定向逐跳重新校验。
- 端口缺省只允许 443；80 仅在规则显式声明时允许。
- 规则按账号/工作区配置，单沙箱可进一步收窄，不能放大。
- 现有 `network: bool` 入参保留兼容：`false` 映射 `deny`，`true` 映射 `public`；allowlist 需要新字段，旧客户端不传时按 `deny` 处理。

### 2.1 跨节点执行模型（策略下发 + 本地判定）

sandboxd 部署在独立节点、与应用机内网不互通时，执行面采用下面的模型：

- **策略快照随创建下发**：`POST /v1/sandboxes` 带 `sandbox_id`（workspace-service 的沙箱行 id）与 `egress`（归一化后的 `mode/default/rules`）；策略在沙箱生命周期内视为不可变，重建会随新运行时重新下发。
- **sandboxd 本地判定**：egress proxy 在 sandboxd 节点按 §2 语义本地求值，不依赖跨节点回调；规则匹配、私网/回环/链路本地/保留/组播/CGNAT/元数据拦截、端口校验与 workspace-service 的 `evaluate_egress` 保持同一语义。
- **出口节点 DNS pinning**：域名解析必须在 sandboxd 节点（实际出网节点）完成；校验所有解析结果后固定连接的 IP，连接期间不重解析，防止跨节点解析差异与 rebinding 绕过。
- **结构性隔离**：`deny` 无网络；`allowlist`/`public` 沙箱只挂在每沙箱独立的内部网络，唯一出口是 egress proxy，不能直接访问公网、DNS 或宿主/内网资源（包括 metadata 地址）。
- **审计与计量拉取**：sandboxd 本地记录连接事件，workspace-service 经现有 app → sandboxd 控制面接口按 sandbox 拉取（`GET /v1/sandboxes/{id}/egress-events?since=&limit=`，返回 `events/next_cursor/has_more`），按 `seq` 游标写入 `sandbox_audit_events`（`action=sandbox.egress`，允许与拒绝都记）；后台循环定期拉取，销毁/回收/过期重建前再尽力拉一次，并读取 `egress-stats` 累计统计写入 `sandbox_usage_events`。拉取失败不阻塞沙箱连接或销毁，事件在 sandboxd 侧缓冲重试。
- **fail-closed**：本地策略缺失/形状非法、解析失败、代理内部错误一律拒绝；`public` 也走同一 proxy 与私网/元数据拦截，不退化成直连公网。

## 3. 凭据代理

> 本节是目标契约，**当前未落地**：服务端不接受凭据引用，也不会向沙箱下发 surrogate token；在 sandboxd 代理与 TLS 策略确定前，凭据注入不得启用。

- 真实 secret 只存在于宿主机 keystore（与连接器凭证同一套加密与轮换口径）；沙箱内环境变量、文件与进程内存都不得出现明文。
- 沙箱拿到的是 **surrogate token**：绑定 `(account_id, sandbox_id, origin, scope, expires_at)`，不可跨 origin 使用，TTL 默认不超过沙箱剩余 TTL。
- 出网代理在校验目标命中 allowlist 且 token 绑定 origin 一致后，才把 surrogate token 替换为真实凭据；替换只发生在代理内存，不落日志。
- 代理支持的注入位置：请求头（如 `Authorization`、私有 API key 头）。浏览器 cookie 注入与 cookie jar 托管属于后续能力，v1 不承诺。
- token 可撤销：连接断开、沙箱销毁、账号停用、策略变更时立即失效；重放超出 TTL 返回 `sandbox.credential_expired`。
- 代理不缓存响应正文；只保留连接元数据。

## 4. 审计

每次出站连接至少记录：

| 字段                                           | 说明                               |
| ---------------------------------------------- | ---------------------------------- |
| `account_id` / `workspace_id` / `sandbox_id`   | 归属                               |
| `host` / `port` / `resolved_ip`                | 目标；`resolved_ip` 仅管理员可见   |
| `decision` / `rule_id`                         | allow / deny 与命中规则            |
| `method` / `status` / `bytes_in` / `bytes_out` | 结果与体量（L7 可见时才有 method） |
| `credential_token_id`                          | surrogate token 标识，不含明文     |
| `duration_ms` / `started_at`                   | 时间                               |

- 被拒连接必须对账号可见（至少计数与最近 N 条），便于排查“为什么 Agent 连不上”。
- 审计保留期与导出遵循管理面既有口径；导出不包含真实凭据与响应正文。
- 代理故障默认 **fail-closed**：拿不到策略或 keystore 时拒绝出站，而不是放行。
- 跨节点执行模式下，连接事件先在 sandboxd 本地落盘/缓冲，再由 workspace-service 经控制面拉取聚合（按事件 `seq` 游标推进，重复拉取幂等）；拉取延迟与失败不能改变“拒绝连接”的本地判定结果。

## 5. 计量与配额

- **`sandboxMs`**：按账号/工作区累计沙箱存活时长与执行时长，作为配额与计费维度；单次 `duration_ms` 已有审计，本契约要求累计汇总。
- **出网体量**：按账号/工作区累计请求数、入/出字节；可按 host 聚合。生命周期结束（销毁/过期/回收/重建）前拉取 sandboxd `egress-stats` 的 allow/deny/bytes_in/bytes_out 存入 `sandbox_usage_events`，`GET /v1/sandbox-usage` 汇总；按 host 明细可从 `sandbox.egress` 事件审计聚合。
- **配额**：超出时在沙箱创建或首次出站时拒绝，返回 `sandbox.quota_exceeded`；已运行沙箱按策略降级为 `deny`，不静默续放。（当前仅出网配额未实现。）
- 计量事件走既有 outbox 口径，保证“状态改了事件一定发”；消费方按事件 id 幂等。

## 6. 错误码

| 错误码                       | 含义                              |
| ---------------------------- | --------------------------------- |
| `sandbox.egress_denied`      | 目标未命中 allowlist 或被显式拒绝 |
| `sandbox.egress_dns_failed`  | 解析失败或解析到非公网地址        |
| `sandbox.egress_timeout`     | 连接/代理超时                     |
| `sandbox.credential_missing` | 目标需要凭据但账号未配置          |
| `sandbox.credential_expired` | surrogate token 过期或被撤销      |
| `sandbox.credential_scope`   | token 与目标 origin/scope 不匹配  |
| `sandbox.quota_exceeded`     | 沙箱时长、并发或出网体量超限      |
| `sandbox.egress_unavailable` | 代理不可用（fail-closed）         |

## 7. 不变量

1. 默认拒绝；`public` 也必须拒绝私网、回环、链路本地、保留、CGNAT 与元数据地址。
2. 真实凭据永不进入沙箱文件系统、环境变量或进程参数。
3. surrogate token 与 origin、scope、沙箱绑定，不可跨账号/跨沙箱复用。
4. 每次连接都经过策略判定与审计；没有“隐式放行”。跨节点模式下判定在 sandboxd 本地按创建时下发的策略快照执行，审计事件随后经控制面拉取聚合。
5. 重定向逐跳校验，DNS 结果固定，防止 rebinding 绕过；解析与连接固定在 sandboxd 出口节点。
6. 代理或 keystore 不可用时 fail-closed。
7. 策略只允许在账号/工作区层收窄，不允许沙箱内自行放大。

## 8. 与工具出站的关系

- `tool-service` 的 `fetch` / `web_search` 与 MCP 出站是**服务端进程出网**，继续走 `is_public_address` / net guard 的校验，不经过沙箱代理。
- 沙箱出网是**沙箱内进程出网**，由 sandboxd 侧代理实施；两者共享同一套“私网/元数据永远拒绝”的语义，但执行点与审计分开。
- 浏览器工具的所有导航与下载都走沙箱出网策略；`browser.navigation_denied` 是策略拒绝在工具层的投影。

## 9. 残余风险

- **加密流量不可见**：allowlist 只能控域名与连接，不能阻止通过允许域名外传数据（例如把内容贴到允许的粘贴站）。
- **域名粒度不足**：共享域名/CDN 下，放行一个域名可能顺带放行同域的其他租户路径；L7 路径规则只在明文 HTTP 或显式解密部署下可用。
- **DNS 与 IP 变化**：短 TTL、CDN 调度与 rebinding 仍可能造成策略与实际目标不一致，需要“解析后固定 + 逐跳复核”兜底。
- **凭据代理覆盖面**：只支持请求头注入时，依赖 cookie 的站点仍需在沙箱内登录，登录态本身成为新的敏感面。
- **代理单点**：代理故障即全禁；需要多副本与健康检查，但 fail-closed 语义不变。
- **计量精度**：字节统计依赖代理实现，TLS 下只能统计连接级体量，不能按资源细分。
- **策略快照时效**：当前沙箱出网策略仅在创建/重建时下发，运行中的沙箱不会热更新；需要收紧策略时必须重建沙箱。
- **审计拉取延迟**：跨节点模式下审计/计量经控制面拉取，存在聚合延迟；连接判定本身不受拉取失败影响。
