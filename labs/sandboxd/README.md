# lab-sandboxd：给 Agent 用的 gVisor 沙箱服务

状态：active
开始：2026-12-22

## 想验证什么

- 在没有 `/dev/kvm` 的 KVM 虚拟机上，用 gVisor（`runsc`）提供 Agent 可用的隔离沙箱执行服务：HTTP API 创建沙箱、执行命令、读写文件、PTY 终端，到期自动回收。
- 用每个沙箱独立的 egress proxy 实现 `deny` / `allowlist` / `public` 三种出网模式，验证 DNS pinning、私网/元数据地址拦截、fail-closed 与逐沙箱出网审计。

## 运行方式

```sh
cd labs/sandboxd
uv sync
uv run python -m lab_sandboxd.app      # 需要 Docker + runsc；监听 SANDBOXD_BIND:SANDBOXD_PORT
uv run ruff check .
uv run pytest                          # 策略单测；e2e 在未设置 SANDBOXD_TOKEN 时自动跳过
```

- 模块在 `lab_sandboxd/`：`app.py` 是 FastAPI 服务入口，路由/网络/出网代理按领域拆分；`egress_proxy.py` 是兼容入口与门面，容器内挂载整个 `lab_sandboxd/` 包并用 `python -m lab_sandboxd.egress_proxy` 启动。
- 部署样例在 `deploy/`（systemd unit 用 `python -m lab_sandboxd.app` 启动）；持续更新脚本、timer 与环境样例也在该目录。
- 默认端口 8088，沿用原服务运维约定，与主仓服务端口不冲突；部署前确认节点满足下方前置条件。

### 部署节点前置条件（Ubuntu 24.04）

- Python 3.12、`uv`、`git`、`curl`、`flock`（util-linux）与 systemd；`uv` 推荐安装到 `/usr/local/bin/uv`（update unit 的 PATH 已包含），也可在 `/etc/sandboxd/sandboxd-update.env` 中用 `SANDBOXD_UV_BIN=/absolute/path/to/uv` 指定绝对路径。更新脚本启动时会检查 `git`、`uv`（或 `SANDBOXD_UV_BIN`）、`curl`、`flock`、`systemctl`，缺失时给出明确错误并退出。
- 运行 sandboxd 的机器需要可用的 Docker daemon，并注册 gVisor `runsc` runtime（`docker info --format '{{json .Runtimes}}'` 能看到 `runsc`）；`iptables` 可用；服务以 root 运行以访问 Docker socket 与 iptables。
- 预拉白名单镜像：`docker pull krccr.ccs.tencentyun.com/beauty/sandbox:1 python:3.11-slim node:20-slim ubuntu:24.04`（egress proxy 复用 `python:3.11-slim`）。`beauty/sandbox:1` 是生产默认的执行沙箱镜像（含 `git`、Python、Node、uv、pnpm 与编译工具链，见 `deploy/docker/sandbox.Dockerfile`），由 Release 流水线构建推送；节点需先 `docker pull` 并把该镜像写入 `SANDBOXD_IMAGES` 后 `systemctl restart sandboxd`。
- 仓库拉取在沙箱内执行：workspace-service 生产配置 `WORKSPACE__SNAPSHOT_MIRROR_ENABLED=false`、`WORKSPACE__SANDBOX_NETWORK=allowlist`、`WORKSPACE__SANDBOX_DEFAULT_EGRESS_HOSTS=github.com,codeload.github.com`；sandboxd 侧需保持 `SANDBOXD_EGRESS_PROXY_ENABLED=1`，allowlist 才会真正放行 GitHub 443。
- 复制 `deploy/sandboxd.env.example` 到 `/etc/sandboxd/sandboxd.env`，至少修改 `SANDBOXD_TOKEN`、监听地址与出网开关；不设置 `SANDBOXD_TOKEN` 时进程会直接退出。`SANDBOXD_BIND` 默认 `127.0.0.1`，跨机访问 workspace-service 时设为 `0.0.0.0` 或内网 IP，并限制防火墙来源。
- 修改 `SANDBOXD_BIND` 或 `SANDBOXD_PORT` 后，必须同步设置 `/etc/sandboxd/sandboxd-update.env` 的 `SANDBOXD_HEALTH_URL`，使其指向实际可达的监听地址与端口（例如独立实例监听 `127.0.0.1:18088` 时设为 `http://127.0.0.1:18088/healthz`），否则自动更新会误判健康检查失败并回滚。
- 如果覆盖了 `SANDBOXD_WORKSPACE_ROOT`、`SANDBOXD_STATE_FILE`、`SANDBOXD_AUDIT_ROOT` 或 `SANDBOXD_RESOLV_CONF`，必须同步调整 systemd unit 的 `ReadWritePaths`（把对应目录/文件加进去），否则在 `ProtectSystem=full` 下服务写入会失败。独立部署/多实例应使用独立 unit、独立 root/数据目录、独立端口与 Token，以及与生产区分的 Docker 网络/桥名/网段。

### 对接 workspace-service

workspace-service 的 `sandboxd` provider 直接调用同一套 `/v1/sandboxes` REST API，无需额外注册；配置：

```dotenv
WORKSPACE__SANDBOX_PROVIDER=sandboxd
WORKSPACE__SANDBOX_SANDBOXD_URL=http://<sandboxd-node>:8088
WORKSPACE__SANDBOX_SANDBOXD_TOKEN=<与 SANDBOXD_TOKEN 相同>
WORKSPACE__SANDBOX_SANDBOXD_IMAGE=krccr.ccs.tencentyun.com/beauty/sandbox:1
WORKSPACE__SANDBOX_SANDBOXD_REQUEST_TIMEOUT_SECONDS=30
# 使用 allowlist 出网时必须同时打开 sandboxd 侧 SANDBOXD_EGRESS_PROXY_ENABLED=1
WORKSPACE__SANDBOX_SANDBOXD_EGRESS_SUPPORTED=true
```

`WORKSPACE__SANDBOX_SANDBOXD_EGRESS_SUPPORTED=false` 时 allowlist 创建会被拒绝，不会退化成 public；deny/public 模式可直接使用。

## 结论

- 已在 Ubuntu 24.04 云服务器上验证：无 `/dev/kvm` 时 gVisor 可以支撑 Agent 沙箱的创建、exec、文件读写、PTY 与 TTL 回收。
- egress proxy 模式已落地 `deny` / `allowlist` / `public` 三种出网策略；DNS pinning、私网与云元数据地址拦截、失败即拒绝（fail-closed）与逐沙箱审计均有单测覆盖（策略单测 85 passed，e2e 需真实运行环境）。
- 已知限制：代理只支持 HTTP(S)；PTY 不跨 WebSocket 连接保持状态；无 GPU / Docker-in-Docker；HTTP 明文传输等。

## 遗留与下一步

- 服务本身依赖宿主 Docker socket 与 iptables，以 root 运行；如后续转正到 `services/`，需要单独梳理部署、权限边界与 TLS 终止。
- 当前为留档迁移：代码与部署样例已收进 lab，主仓不感知；后续实验迭代继续在本目录更新结论。

---

在这台 Ubuntu 24.04 云服务器上运行的沙箱执行服务。Agent 通过 HTTP API 创建隔离沙箱、执行命令、读写文件，沙箱到期自动回收。

## 为什么不是 microsandbox / Firecracker

microsandbox、Firecracker、E2B、Kata 都依赖 `/dev/kvm`。这台机器是未开启嵌套虚拟化的 KVM 虚拟机，没有 `/dev/kvm`，因此改用 **gVisor**：

- gVisor 是用户态内核，拦截并模拟系统调用，不需要 KVM；
- 隔离性强于普通 Docker 容器（容器内看到的内核是 `4.19.0-gvisor`，`/proc`、`/sys`、`/dev` 均为模拟）；
- 代价是部分系统调用/设备不可用（无 GPU、无 Docker-in-Docker、部分 ioctl 不支持）。

## 架构

```text
Agent --HTTP(Bearer)--> sandboxd (FastAPI, 0.0.0.0:8088; 内网 10.8.0.14 / 公网 101.33.78.123)
                           |  Docker SDK
                           v
                     Docker + runsc (gVisor)
                           |
          +----------------+----------------+
          v                v                v
   beauty/sandbox:1   python:3.11-slim   node:20-slim   ubuntu:24.04
   每个沙箱: 独立 workspace + 独立网络命名空间
```

- 沙箱容器：`--runtime=runsc`、`cap-drop ALL`、`no-new-privileges`、非特权、pids/内存/CPU 限制。
- 工作区：宿主机 `/var/lib/sandboxd/workspaces/<id>` 挂载到容器 `/workspace`，可跨多次 exec 持久化。
- **出网模式（`SANDBOXD_EGRESS_PROXY_ENABLED=1` 时生效）**：
  - `network=false` 且无 `egress` → **deny**：Docker `--network none`，无网络、无 DNS。
  - `network=false` 且有 `egress` → **allowlist**：每沙箱独立 `internal` bridge，只能访问本沙箱的 egress proxy。
  - `network=true` → **public**：同样走 per-sandbox proxy；只允许公网，拒绝私网/回环/链路本地/保留/组播/CGNAT/云元数据/IP 字面量。
  - 每个沙箱一个 egress proxy 容器（双网卡：沙箱 internal 网络 + `sandboxd-egress`），是唯一能连接外网的实体；沙箱通过 `HTTP_PROXY`/`HTTPS_PROXY` 使用 HTTP 代理和 `CONNECT`，代理不做 TLS 解密。
  - 域名在 sandboxd 节点本地解析（DNS pinning）：校验所有解析结果，固定连接已校验 IP，不在连接内重新解析。
  - 策略校验失败、代理不可用、DNS 失败、超时、非 HTTP(S) 协议 → 一律拒绝（fail-closed）；每个新连接重新做策略判定。
  - 沙箱只能拿到 proxy 地址，拿不到策略规则或任何密钥。
- **旧版模式（`SANDBOXD_EGRESS_PROXY_ENABLED=0`）**：完全保持旧行为；`network=true` 走 `br-sandboxd` 直连公网 + 旧的主机 iptables 阻断，`egress` 字段会被拒绝。

## 鉴权

所有 `/v1/*` 接口都需要：

```text
Authorization: Bearer <token>
# 或
X-API-Key: <token>
```

Token 存放在 `/etc/sandboxd/sandboxd.env`（权限 600）：

```bash
grep SANDBOXD_TOKEN /etc/sandboxd/sandboxd.env
```

`/healthz` 不需要鉴权。当前 `SANDBOXD_BIND=0.0.0.0`，服务监听所有网卡；公网 IP `101.33.78.123` 能否访问取决于腾讯云 Lighthouse 防火墙入站规则。公网暴露时请先阅读下面的「公网暴露加固」。

## 公网暴露加固

当前绑定 `0.0.0.0`，公网可达性由云防火墙决定。暴露前至少做这几件事：

1. **安全组/防火墙只放行 Agent 的出口 IP** 到 TCP 8088，不要对 `0.0.0.0/0` 开放。本机是腾讯云**轻量应用服务器 Lighthouse**（实例名 `lh-...`），入站规则在 **Lighthouse 控制台 → 实例 → 防火墙**，不是 CVM 安全组。添加规则：应用类型「自定义」、协议 `TCP`、端口 `8088`、来源填 Agent 公网出口 IP/32。
2. **必须走 TLS**：当前是明文 HTTP，Token 会在公网明文传输。可用带域名的 Caddy/Nginx 自动 HTTPS，或 Cloudflare Tunnel（无需开放入站端口）。
3. **定期轮换 Token**：修改 `SANDBOXD_TOKEN` 后 `systemctl restart sandboxd`。
4. **限制沙箱出网**：优先使用 `egress` allowlist，只放行业务需要的域名/端口；仅 public 模式会放行任意公网 HTTP(S) 目标。拿到 Token 的人仍可在规则内发起请求，流量会从本机 IP 出去。
5. **关注滥用**：默认只有 2 个沙箱，公开 API 可能被刷；建议在安全组/反向代理层加速率限制。
6. `/healthz` 无需鉴权，会暴露沙箱数量等少量信息；如介意，可在反向代理层屏蔽。

## API

### 创建沙箱

```bash
curl -s -X POST http://10.8.0.14:8088/v1/sandboxes \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"image":"python:3.11-slim","ttl_seconds":3600,"network":true,"memory_mb":384,"cpus":1}'
```

请求字段（都可省略）：

| 字段          | 默认               | 说明                                                                                                                  |
| ------------- | ------------------ | --------------------------------------------------------------------------------------------------------------------- |
| `image`       | `python:3.11-slim` | 白名单：`krccr.ccs.tencentyun.com/beauty/sandbox:1`（生产默认）/ `python:3.11-slim` / `node:20-slim` / `ubuntu:24.04` |
| `network`     | `true`             | `false` 时断网或进入 allowlist（由 `egress` 决定）；`true` 为 public 模式                                             |
| `memory_mb`   | 384                | 128–1024                                                                                                              |
| `cpus`        | 1.0                | 0.1–2.0                                                                                                               |
| `ttl_seconds` | 3600               | 10–86400，到期自动删除                                                                                                |
| `owner`       | `""`               | 调用方标识，方便排查；`GET /v1/sandboxes?owner=` 可按其查询                                                           |
| `env`         | `{}`               | 注入容器的环境变量                                                                                                    |
| `sandbox_id`  | 省略               | 调用方沙箱关联标识，最长 32 字符的不透明字符串，仅用于审计事件关联                                                    |
| `egress`      | 省略               | allowlist 出网策略；只能与 `network=false` 一起使用                                                                   |

响应含 `id`、`expires_at`、`status`、`sandbox_id`、`egress_mode`、`egress` 等。

#### `egress` 结构

```json
{
  "mode": "allowlist",
  "default": "deny",
  "rules": [
    { "host": "api.example.com", "ports": [443], "decision": "allow" },
    { "host": "*.trusted.test", "ports": [443, 8443], "decision": "allow" },
    { "host": "blocked.example.com", "ports": [443], "decision": "deny" }
  ]
}
```

- `mode` 只接受 `"allowlist"`；`default` 只接受 `"deny"`（可省略，默认 `deny`）。
- `rules` 至少包含一条 `allow` 规则；规则之间 `deny` 优先于 `allow`。
- `host` 必须是完整域名或 `*.example.com` 单前导通配符；拒绝 IP 字面量、`localhost`、`.local`/`.internal` 后缀、协议前缀、端口、路径、空白和非法字符；通配符不匹配 apex 本身。
- `ports` 缺省为 `[443]`，范围 1–65535，自动去重排序；80 只有显式声明才允许；端口必须精确命中。
- `decision` 只接受 `"allow"` 或 `"deny"`。
- 输入非法、策略结构非法、或无法执行策略时创建直接返回 **4xx**，不会降级为 public/直连。策略在沙箱生命周期内不可变。

#### 出网判定语义

- 永远拒绝：空 host、`localhost`、`.localhost`/`.local`/`.internal`、IP 字面量；解析结果或目标属于私网、回环、链路本地、保留、组播、未指定、CGNAT、IPv4-mapped 私网、云元数据（`169.254.0.0/16`）以及 `SANDBOXD_BLOCK_CIDRS` 中的地址（含本节点公网 IP）。
- allowlist：精确/通配符匹配、端口精确、显式 deny 优先、未命中默认拒绝；解析到被拦截地址、DNS 失败/超时、连接超时、代理异常一律拒绝。
- public：允许公网目标，但仍执行上述全部地址拦截。
- 仅支持 HTTP 代理请求和 HTTPS `CONNECT` 隧道；非 HTTP(S) 协议明确拒绝（不自动跟随重定向，不做 TLS 解密）。

### 执行命令

```bash
curl -s -X POST http://10.8.0.14:8088/v1/sandboxes/$SID/exec \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"cmd":"python -V && ls -la /workspace","timeout_seconds":30}'
```

| 字段              | 说明                                                                   |
| ----------------- | ---------------------------------------------------------------------- |
| `cmd`             | 字符串（默认经 `/bin/sh -lc` 执行）或 argv 数组                        |
| `shell`           | `cmd` 为数组时可设为 `true` 用 shell 执行                              |
| `cwd`             | 默认 `/workspace`，相对路径按 `/workspace` 解析                        |
| `env`             | 本次执行的额外环境变量                                                 |
| `timeout_seconds` | 默认 60，最大 600；超时返回 `exit_code=124`、`timed_out=true`          |
| `detach`          | `true` 时后台执行并立即返回 `exec_id`；不传 `timeout_seconds` 则不限时 |

返回：`exit_code`、`stdout`、`stderr`、`timed_out`、`truncated`、`duration_ms`。
stdout/stderr 合计最多 1 MiB，超出截断。

### 文件操作

工作区根目录固定为 `/workspace`，API 里的 `path` 是相对路径（禁止 `..` 和绝对路径）。

```bash
# 上传（原始请求体）
curl -s -X PUT "http://10.8.0.14:8088/v1/sandboxes/$SID/files?path=data/input.csv" \
  -H "Authorization: Bearer $TOKEN" --data-binary @input.csv

# 下载
curl -s "http://10.8.0.14:8088/v1/sandboxes/$SID/files?path=data/output.csv" \
  -H "Authorization: Bearer $TOKEN" -o output.csv

# 列目录
curl -s "http://10.8.0.14:8088/v1/sandboxes/$SID/files/list?path=data" \
  -H "Authorization: Bearer $TOKEN"

# 删除
curl -s -X DELETE "http://10.8.0.14:8088/v1/sandboxes/$SID/files?path=data/output.csv" \
  -H "Authorization: Bearer $TOKEN"
```

单文件上传/下载上限 32 MiB。

### PTY / 交互式终端

WebSocket 端点：

```text
ws://10.8.0.14:8088/v1/sandboxes/{id}/pty?cmd=/bin/bash%20-i&cwd=/workspace&cols=120&rows=30
```

鉴权方式（任选其一）：

- HTTP Header：`Authorization: Bearer <token>`
- 浏览器子协议：`new WebSocket(url, ["bearer", "<token>"])`
- `?token=<token>`（会进入访问日志，不建议）

帧协议：

- 服务端 → 客户端：原始 PTY 字节流（binary）。
- 客户端 → 服务端：binary 帧作为 stdin；text 帧默认也作为 stdin。
- text 帧以 `{` 开头时按控制消息处理：
  - `{"type":"resize","cols":120,"rows":30}`
  - `{"type":"input","data":"ls -la\n"}`
- 如果需要输入字面 JSON，请用 binary 帧。

Python 示例（需要 `pip install websockets`）：

```python
import asyncio, json, websockets


async def main(sid, token):
    url = f"ws://10.8.0.14:8088/v1/sandboxes/{sid}/pty"
    headers = {"Authorization": f"Bearer {token}"}
    async with websockets.connect(url, additional_headers=headers) as ws:
        await ws.send("cd /tmp && export FOO=bar\n")
        await ws.send("pwd; echo $FOO\n")
        print(await ws.recv())  # 原始 PTY 输出
        await ws.send(json.dumps({"type": "resize", "cols": 132, "rows": 50}))


asyncio.run(main(SID, TOKEN))
```

说明：

- **连接期间** `cd`、`export`、`venv activate` 等状态保留。
- 连接断开后服务端会杀掉该 shell；重连是新 shell。
- 跨 WebSocket 重连、或跨独立 HTTP exec 的持久 shell，需要 tmux 或常驻 broker，当前未实现。
- 默认最多 2 个并发 PTY（`SANDBOXD_MAX_PTY_SESSIONS`）。

### 出网审计与流量统计

按 sandboxd 内部 id 拉取，鉴权与控制面 token 相同：

```bash
# 游标增量拉取（since=0 从头；limit 最大 500）
curl -s -H "Authorization: Bearer $TOKEN" \
  "http://10.8.0.14:8088/v1/sandboxes/$SID/egress-events?since=0&limit=100"

# 按 host/decision/reason 汇总
curl -s -H "Authorization: Bearer $TOKEN" \
  "http://10.8.0.14:8088/v1/sandboxes/$SID/egress-stats"

# 清理已消费事件（保留 seq > up_to）
curl -s -X DELETE -H "Authorization: Bearer $TOKEN" \
  "http://10.8.0.14:8088/v1/sandboxes/$SID/egress-events?up_to=100"
```

事件字段：`seq`（递增游标）、`id`、`sandbox_id`（调用方传入值，缺失时为 sandboxd id）、`sandboxd_id`、`host`、`port`、`resolved_ip`、`decision`、`reason`、`rule`（命中规则）、`method`、`status`、`bytes_in`、`bytes_out`、`duration_ms`、`started_at`。

`reason` 至少区分：`default_deny`、`explicit_deny`、`blocked_address`、`dns_failure`、`timeout`、`proxy_error`、`policy_unavailable`、`connect_error`、`unsupported_protocol`、`invalid_host`。

行为说明：

- 返回 `events`、`next_cursor`、`has_more`；相同 `since` 重复拉取结果一致（幂等）。
- 审计落盘在 `/var/lib/sandboxd/audit/<sandbox-id>/events.jsonl`，按 `SANDBOXD_EGRESS_MAX_AUDIT_BYTES` 有界截断；消费后可用上面的 DELETE 清理。
- 审计拉取失败/未拉取不会影响代理连接判定（写审计是 best-effort）。
- 沙箱销毁/过期后，代理容器、隔离网络、iptables 链、策略映射和审计目录一并清理。

### 其他

```bash
# 列表 / 详情 / 延长 TTL / 删除
curl -s -H "Authorization: Bearer $TOKEN" http://10.8.0.14:8088/v1/sandboxes
curl -s -H "Authorization: Bearer $TOKEN" http://10.8.0.14:8088/v1/sandboxes/$SID
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"ttl_seconds":7200}' http://10.8.0.14:8088/v1/sandboxes/$SID/extend
curl -s -X DELETE -H "Authorization: Bearer $TOKEN" http://10.8.0.14:8088/v1/sandboxes/$SID

# 容器日志
curl -s -H "Authorization: Bearer $TOKEN" "http://10.8.0.14:8088/v1/sandboxes/$SID/logs?tail=200"

# 健康检查（无需 Token）
curl -s http://10.8.0.14:8088/healthz
```

## 运维

```bash
systemctl status sandboxd          # 状态
systemctl restart sandboxd         # 重启（会接管已有沙箱）
journalctl -u sandboxd -f          # 日志
docker ps --filter label=sandboxd.managed=true
```

配置文件：`/etc/sandboxd/sandboxd.env`。常用项：

| 变量                               | 当前值                            | 说明                                                                         |
| ---------------------------------- | --------------------------------- | ---------------------------------------------------------------------------- |
| `SANDBOXD_BIND`                    | `0.0.0.0`                         | 监听地址；改回 `10.8.0.14` 即仅内网                                          |
| `SANDBOXD_MAX_SANDBOXES`           | 2                                 | 并发沙箱上限（内存约束）                                                     |
| `SANDBOXD_DEFAULT_MEMORY_MB`       | 384                               | 默认内存                                                                     |
| `SANDBOXD_MAX_MEMORY_MB`           | 1024                              | 单沙箱内存上限                                                               |
| `SANDBOXD_DEFAULT_TTL`             | 3600                              | 默认 TTL                                                                     |
| `SANDBOXD_IMAGES`                  | `beauty/sandbox:1` + 三个通用镜像 | 镜像白名单，逗号分隔；生产默认含 `krccr.ccs.tencentyun.com/beauty/sandbox:1` |
| `SANDBOXD_BLOCK_CIDRS`             | 101.33.78.123/32                  | 额外禁止访问的目标网段                                                       |
| `SANDBOXD_RESOLV_CONF`             | `/var/lib/sandboxd/resolv.conf`   | 沙箱 DNS 配置（旧版/public 直连与 proxy 容器用）                             |
| `SANDBOXD_MAX_PTY_SESSIONS`        | 2                                 | 并发 PTY 终端上限                                                            |
| `SANDBOXD_EGRESS_PROXY_ENABLED`    | `1`                               | 出网策略总开关；`0` 完全回到旧行为                                           |
| `SANDBOXD_EGRESS_NETWORK`          | `sandboxd-egress`                 | proxy 出网网络名                                                             |
| `SANDBOXD_EGRESS_BRIDGE`           | `bre-egress`                      | proxy 出网桥名                                                               |
| `SANDBOXD_EGRESS_SUBNET`           | `172.29.0.0/16`                   | proxy 出网网段                                                               |
| `SANDBOXD_EGRESS_GATEWAY`          | `172.29.0.1`                      | proxy 出网网关                                                               |
| `SANDBOXD_PROXY_IMAGE`             | `python:3.11-slim`                | egress proxy 容器镜像（需提前 `docker pull`）                                |
| `SANDBOXD_PROXY_PORT`              | 3128                              | 沙箱内部 proxy 端口                                                          |
| `SANDBOXD_AUDIT_ROOT`              | `/var/lib/sandboxd/audit`         | 审计目录                                                                     |
| `SANDBOXD_EGRESS_CONNECT_TIMEOUT`  | 5                                 | proxy 连接上游超时（秒）                                                     |
| `SANDBOXD_EGRESS_DNS_TIMEOUT`      | 5                                 | proxy 本地 DNS 解析超时（秒）                                                |
| `SANDBOXD_EGRESS_RELAY_TIMEOUT`    | 300                               | CONNECT/HTTP 隧道空闲超时（秒）                                              |
| `SANDBOXD_EGRESS_MAX_AUDIT_BYTES`  | 2097152                           | 单沙箱审计文件大小上限（超出截断最旧一半）                                   |
| `SANDBOXD_EGRESS_EVENTS_MAX_LIMIT` | 500                               | 审计拉取单页上限                                                             |

改完执行 `systemctl restart sandboxd`。

**扩容**：这台机器 2 vCPU / 3.6 GiB，当前只剩约 2 GiB 可用。`MAX_SANDBOXES=2` 是按内存留的安全余量。要提高并发，先升配内存，再调 `SANDBOXD_MAX_SANDBOXES` 和内存上限。每个沙箱建议至少预留 448 MiB（384 工作负载 + gVisor 开销）。

**加镜像**：先把镜像 `docker pull` 下来，再把它加入 `SANDBOXD_IMAGES` 并重启。不要在 API 里放开任意镜像，否则等于允许拉取任意内容。

**换 Token**：修改 `SANDBOXD_TOKEN` 后重启服务；旧 Token 立即失效。

**磁盘**：工作区没有硬配额，受 50 GiB 系统盘约束。删除沙箱会删除对应工作区；长期使用建议定期检查 `du -sh /var/lib/sandboxd/workspaces/*`。

### 持续更新（无 Docker 部署通道）

部署节点不需要 Docker 镜像/registry；只要 `git`、`uv`、`curl`、Python 3.12 与 systemd。脚本按 `main` 最新 commit 更新，版本目录隔离：

```text
 /opt/sandboxd/
   update-sandboxd.sh
   releases/<git-sha>/       # 源码 + 独立 .venv（uv sync --frozen --no-dev）
   current -> releases/<git-sha>
```

首次接入：

```bash
install -d -m 755 /opt/sandboxd/releases
install -m 755 deploy/update-sandboxd.sh /opt/sandboxd/update-sandboxd.sh
install -m 644 deploy/sandboxd.service deploy/sandboxd-update.service \
  deploy/sandboxd-update.timer /etc/systemd/system/
install -m 600 deploy/sandboxd-update.env.example /etc/sandboxd/sandboxd-update.env
systemctl daemon-reload
systemctl enable --now sandboxd-update.timer
systemctl start sandboxd-update.service   # 立即拉取首个版本并启动 sandboxd
```

脚本行为：检查前置命令（`git`/`uv`/`curl`/`flock`/`systemctl`）→ `flock` 串行（已有更新运行时记录 `skip` 并以 0 退出，不修改 `current`/release，适合 timer 周期调用）→ `git ls-remote` 比较当前 `.sha`（相同则记录已是最新并退出）→ 稀疏克隆 `labs/sandboxd` → 在临时目录构建新 release 并执行 `uv sync --frozen --no-dev` → 拒绝删除 `current` 或回滚候选 `prev` 指向的 release → 原子切换 `current` → `systemctl restart sandboxd` → 轮询 `/healthz`（要求 `status=ok`）→ 失败切回上一个 release、重启并再次用同一健康检查逻辑确认回滚版本恢复健康，输出回滚成功/失败日志并返回非 0。可用 `/etc/sandboxd/sandboxd-update.env` 覆盖仓库、分支、子目录、服务名、健康检查地址、uv 路径与保留版本数；私有仓库可改用 SSH 地址并配置只读 deploy key（脚本默认禁止交互式凭据提示）。

注意：默认 `SANDBOXD_KEEP_RELEASES=0` 表示保留所有历史 release（每个 release 约 20+ MB，包含独立 `.venv`）。启用清理（`KEEP>0`）时，脚本会先检查所有运行中或已停止的 Docker 容器的 Mount Source：仍挂载旧 release 下 `lab_sandboxd/` 的 egress proxy 容器会阻止删除对应 release；Docker 查询失败时整体跳过清理，避免误删；`current` 与回滚候选 `prev` 永远跳过。磁盘空间有限时建议监控 `df -h /opt/sandboxd` 与 `du -sh /opt/sandboxd/releases/*`，确认旧沙箱全部过期/删除后再设置 `KEEP>0` 或手工清理无引用目录。sandboxd 运行时仍依赖本机 Docker + `runsc`，这里只是不使用 Docker 作为部署方式。

## 安全边界与已知限制

- 出网隔离规则按每个沙箱的 bridge（`brs...`）在 `INPUT`/`FORWARD` 链上生效；服务启动和每 60 秒重新下发，也可 `systemctl restart sandboxd` 立即恢复。Docker 重启后建议重启 sandboxd。
- egress proxy 模式只支持 HTTP(S)（HTTP 代理请求 + CONNECT）；SOCKS、裸 TCP、UDP 等非 HTTP(S) 协议会被拒绝。沙箱内进程若不读取 `HTTP_PROXY`/`HTTPS_PROXY`，连接会因无路由/被 DROP 而失败（fail-closed），不会直连外网。
- 升级到 proxy 模式后，`network=true` 的旧请求仍可访问公网 HTTP(S)，但不再允许任意非 HTTP(S) 直连；需要完全旧行为时把 `SANDBOXD_EGRESS_PROXY_ENABLED=0` 并重启。
- 沙箱内是 root，但已 `cap-drop ALL`；gVisor 把内核攻击面从宿主内核移到了用户态实现。它不是硬件虚拟化级别的隔离。
- 不支持 GPU、嵌套容器（Docker-in-Docker）、部分 `ioctls`、`/sys` 写操作。
- 单沙箱 OOM 会杀掉该沙箱的内核进程，容器停止；下一次 exec 会自动重启容器，工作区保留。
- PTY 会话只在 WebSocket 连接期间存在；断开即终止，不能跨调用保留 shell 状态。
- HTTP 明文传输，Token 在内网明文可见。若跨不可信网络使用，请在前面加 TLS 反向代理（如 Caddy/Nginx），或让 Agent 走 SSH 隧道。
- 服务本身以 root 运行（需要 Docker socket 和 iptables）。systemd 已启用 `NoNewPrivileges`、`ProtectSystem=full`、`PrivateTmp`，仅允许写 `/var/lib/sandboxd`。

## 测试

```bash
cd labs/sandboxd
uv sync

# 策略 / 匹配 / IP 分类 / DNS pinning / proxy fail-closed 单测
uv run pytest -q tests/test_egress_policy.py

# 端到端（需服务运行且 EGRESS_PROXY_ENABLED=1）
SANDBOXD_URL=http://127.0.0.1:8088 \
SANDBOXD_TOKEN=$(grep '^SANDBOXD_TOKEN=' /etc/sandboxd/sandboxd.env | cut -d= -f2) \
SANDBOXD_AUDIT_ROOT=/var/lib/sandboxd/audit \
SANDBOXD_HOST_PRIVATE_IP=<当前主机私网 IP> \
SANDBOXD_HOST_PUBLIC_IP=<当前主机公网 IP> \
SANDBOXD_REQUIRE_E2E=1 \
uv run pytest -q tests/test_egress_e2e*.py
```

`SANDBOXD_AUDIT_ROOT` 必须与服务端配置一致（默认 `/var/lib/sandboxd/audit`），测试进程会直接读取该环境变量定位审计目录，独立部署时无需修改测试文件。设置 `SANDBOXD_REQUIRE_E2E=1` 后，缺少 `SANDBOXD_TOKEN`、服务不可达或 Docker 不可用时测试会直接失败而不是 skip。
