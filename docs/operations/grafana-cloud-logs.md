# 生产日志外送：Alloy → Grafana Cloud Loki

> 状态：**采集侧已落地**（2026-12-08）。服务侧不改代码——`packages/common/common/logging.py`
> 已按 [observability.md](./observability.md) §4 输出单行 JSON，本文只负责「采集 + 外送 + 查询/告警」。
> 范围：腾讯云应用机（首尔）的 10 个 Python 服务 + `eval-retention` / `migrate` 的 stdout；
> Caddy 访问日志默认不接（见 §10，可选）。

## 1. 定位与边界

| 项         | 结论                                                                                                                               |
| ---------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| 日志归属   | 服务只写 stdout；采集归部署侧。**不自建 Loki/ELK**（observability.md §1 非目标）                                                   |
| 采集器     | Grafana Alloy（Promtail 已 EOL；同一 agent 后续可接指标/Trace）                                                                    |
| 存储       | Grafana Cloud Loki，Free 套餐：**50 GB/月写入、14 天保留、3 个用户**                                                               |
| 与追踪关系 | Trace 仍走 `otel-collector` → Langfuse（[langfuse-observability.md](./langfuse-observability.md)）；日志与 span 用 `trace_id` 对账 |
| 关闭代价   | 日志只留在本机 `json-file`（20m×3），不跨机、不能告警、重启/换机即丢历史                                                           |

架构：

```
beauty-prod 容器 stdout(structlog JSON)
        │  Docker API（不读宿主 *-json.log 文件）
        ▼
Alloy（本机容器，logs profile）
  discovery.docker → relabel(service/env/cluster) → loki.process(JSON)
        │  HTTPS 443 + Basic Auth(logs:write token)
        ▼
Grafana Cloud Loki（首尔区 aws-ap-northeast-2）→ Explore / Logs Drilldown / Alerting / 14 天
```

## 2. 前置：Grafana Cloud 侧（一次性）

1. 在 grafana.com 创建 **Free** Stack，区域选**首尔**（`aws-ap-northeast-2`，与部署机同区、无跨境跳数；
   本 stack 的 Loki 实例页显示 `South Korea - aws-ap-northeast-2-0 - loki-prod-052`）。
2. 创建写入凭证，二选一：
   - **Stack → Send Logs → Loki**：页面直接给出 URL / User / Token；
   - **Administration → Cloud access policies**：scope 只勾 `logs:write` → Create token。
3. 记下三个值（token 只显示一次）：

| 名称                 | 形态                                                 |
| -------------------- | ---------------------------------------------------- |
| `GRAFANA_LOGS_URL`   | `https://logs-prod-0xx.grafana.net/loki/api/v1/push` |
| `GRAFANA_LOGS_USER`  | 数字实例 ID（纯数字）                                |
| `GRAFANA_LOGS_TOKEN` | `glc_` 开头                                          |

> 不要用账号 API Key，也不要用 `metrics:write` 的 token；`logs:write` 是唯一需要的权限。

## 3. 服务器侧：启用（10 分钟）

凭据和 platform/services/hosts 一样走 **SOPS 全流程**：`env/` 是渲染目标，`env.enc/` 是密文源。
不要长期维护 `alloy/alloy.env` 之类的手工文件——`env-bootstrap.sh` 每次发布都会整目录替换 `env/`，
手工改动会被下一次渲染覆盖。

```bash
cd /srv/beauty/deploy/tencent   # 需要 sops 与 .sops.yaml（有 age 私钥的机器即可）

# 1) 明文写到渲染目录（0600；env/ 已被 git 忽略）
cp alloy/alloy.env.example env/alloy.env
vi env/alloy.env                # 填真实 URL / 实例 ID / token
chmod 600 env/alloy.env

# 2) 单文件加密入库（避免 --import 重加密整组文件带来的噪声 diff）
sops --encrypt --config .sops.yaml --input-type dotenv --output-type dotenv \
  env/alloy.env > env.enc/alloy.env
git add env.enc/alloy.env && git commit -m "chore(deploy): add grafana cloud logs credentials"

# 3) 渲染并启动（release.sh 会先 SOPS 渲染，再自动带 --profile logs）
bash scripts/env-bootstrap.sh --provider sops
bash scripts/deploy.sh && bash scripts/verify.sh
```

> 首次也可以直接 `bash scripts/env-bootstrap.sh --import --force`（加密整组 `env/*.env`，旧密文不删），
> 但日常新增/轮换建议用上面的单文件命令，PR diff 只出现一个密文文件。

分层模板已含 `.env.example/alloy.env`（占位值；不需要日志外送时删除它，`env.enc/` 中也不要保留）。
如果走**平铺 `.env` → `split-deploy-env.sh`** 的首次迁移路径，把三行直接写进 `deploy/tencent/.env` 即可：
manifest 里的归属类型是 `alloy`，splitter 会把它们单独写进 `env/alloy.env`（不会注入业务容器，
也不像 `deploy` 键那样被跳过）。

启用条件只有一个：**渲染后 `env/alloy.env` 存在**。`deploy.sh` / `release.sh` 检测到该文件才追加
`--profile logs`；没有凭据时完全不创建 Alloy 容器（避免空转/崩溃循环拖住 `up --wait`）。

`.sops.yaml` 需要能匹配 `alloy.env`（仓库已加规则）：

```yaml
- path_regex: (^|/)(env|env\.enc)/alloy\.env$
  age: age1...
```

否则 `sops --encrypt` 会报 `no matching creation rule`——这是新增环境文件时最常见的一步漏配。

> **节点依赖**：本仓库的 age 接收方是 **pq 插件密钥**（`.sops.yaml` 里 `age1pq1…`），所以节点除 `sops`/`age`
> 外还需要 `age-plugin-pq` 在 `deploy` 用户的 `PATH` 里。部署前先验证既有密文能解开（不打印值）：
>
> ```bash
> sudo -u deploy sops --decrypt --input-type dotenv --output-type dotenv \
>   env.enc/platform.env >/dev/null && echo DECRYPT_OK
> ```
>
> 失败则 `release.sh` 会在渲染阶段 fail closed（不动线上），先装插件/修 age key 再发布。

## 4. 采集配置说明（`alloy/config.alloy`）

| 阶段           | 行为                                                                                                  |
| -------------- | ----------------------------------------------------------------------------------------------------- |
| 容器发现       | `discovery.docker` 走 `unix:///var/run/docker.sock`                                                   |
| 过滤           | 只保留 compose 项目 `beauty-prod`；排除 `alloy`（防自反馈）与 `caddy`（访问日志走文件，见 §10）       |
| 标签（低基数） | `service`（compose 服务名）、`env=prod`、`cluster=tencent-seoul`、`instance=app-1`、`stream`、`level` |
| 结构化元数据   | `event` / `request_id` / `trace_id` / `account_id` / `route`：可等值过滤，**不产生新 stream**         |
| 时间戳         | 取日志自带 `timestamp`（UTC ISO8601），解析失败回退采集时间                                           |
| 写入           | `batch_size=1MiB`、`batch_wait=1s`、`remote_timeout=10s`                                              |

为什么要克制标签：Loki 的 stream 由标签组合决定，`route`、`request_id` 进标签会让 stream 数量
爆炸（也直接抬高额度消耗）；仓库的指标侧早有同样约定（observability.md §9.1「禁 account_id/原始 path」）。

**不改业务输出格式**：单行 JSON 是前提。多行堆栈已经收在 `exception` 字段里（JSON 字符串），
不会把一条日志拆成多行；`uvicorn` 自身的启动/崩溃行是纯文本，会以 `level=""` 落库，属预期。

## 5. 验证

### 5.1 凭证冒烟（在服务器上，先排除 Alloy）

```bash
set -a; . env/alloy.env; set +a
curl -sS -o /dev/null -w '%{http_code}\n' \
  -u "${GRAFANA_LOGS_USER}:${GRAFANA_LOGS_TOKEN}" \
  -H 'Content-Type: application/json' \
  -X POST "${GRAFANA_LOGS_URL}" \
  --data-binary "{\"streams\":[{\"stream\":{\"job\":\"smoke-test\"},\"values\":[[\"$(date +%s)000000000\",\"hello from beauty\"]]}]}"
```

期望 `204`。401/403 = token/权限问题；404 = URL 少了 `/loki/api/v1/push`。

### 5.2 Alloy 与水印

```bash
docker compose -f docker-compose.cvm.yml \
  --env-file env/platform.env --env-file release.env \
  --profile logs ps alloy
docker compose -f docker-compose.cvm.yml \
  --env-file env/platform.env --env-file release.env \
  --profile logs logs --tail=50 alloy
```

正常日志里应能看到批次发送成功、没有 `401`/`403`/`429`。排障时可用 UI（无鉴权，只绑回环）：

```bash
ssh -L 12345:127.0.0.1:12345 <deploy-user>@<app-host>
# 本地打开 http://127.0.0.1:12345 → Graph：loki.source.docker / loki.process / loki.write 均应无红色
```

### 5.3 Grafana Cloud 查询

Explore → 数据源 `grafanacloud-<org>-logs`：

```logql
{cluster="tencent-seoul"}                                   // 应列出 10+ 个 service
{cluster="tencent-seoul", level="error"}                    // 错误日志
{cluster="tencent-seoul"} | request_id="<X-Request-ID>"     // 跨服务时间线
{cluster="tencent-seoul"} | trace_id="<trace-id>"           // 与 Langfuse span 对账
{cluster="tencent-seoul"} | event="http_request_slow"       // 慢请求
```

结构化元数据直接以 `| key="value"` 过滤，不需要先 `| json`；`run_id`、`job_id` 等业务字段仍在
JSON 行里，用 `| json | run_id="..."`。

> 低流量时段（刚重启、无人访问）按 `event=` 过滤可能返回空：那是没有请求，不是管道坏了。
> 先用 `{cluster="tencent-seoul"}` 或 `{cluster="tencent-seoul", level=~".+"}` 确认采集仍在写入。

### 5.4 额度

**Administration → Usage → Product Breakdown → Logs**，记录首日 written GB，乘 30 与 50 GB 对比。
首周每天看一次，之后每周一次。

## 6. 常用查询

```logql
// 5xx（先按 event 过滤元数据，再解析 status）
{cluster="tencent-seoul"} | event="http_request" | json | status >= 500

// 5xx 比例（告警主体）
sum(rate({cluster="tencent-seoul"} | event="http_request" | json | status >= 500 [5m]))
/
sum(rate({cluster="tencent-seoul"} | event="http_request" [5m]))

// 未捕获异常 / 上游失败 / job 终态失败
{cluster="tencent-seoul"} | event="unhandled_exception"
{cluster="tencent-seoul"} | event="upstream_error"
{cluster="tencent-seoul"} | event="job_finished" | json | level="error"

// 单个 run 的全生命周期（run_id 在 JSON 行里）
{cluster="tencent-seoul"} | json | run_id="<run_id>"

// 按服务聚合错误速率
sum by (service) (rate({cluster="tencent-seoul", level="error"} [5m]))
```

## 7. 告警（Grafana Cloud Alerting）

联系点用 Email（Free 套餐可用）；规则建在 Stack 内，不依赖本机进程。

| 告警       | LogQL 主体                                                                                                                                                       | 条件              |
| ---------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------- |
| 5xx 比例   | `sum(rate({cluster="tencent-seoul"} \| event="http_request" \| json \| status >= 500 [5m])) / sum(rate({cluster="tencent-seoul"} \| event="http_request" [5m]))` | `> 0.01`，持续 5m |
| 未捕获异常 | `sum(count_over_time({cluster="tencent-seoul"} \| event="unhandled_exception" [5m]))`                                                                            | `> 3`             |
| 采集断流   | `absent_over_time({cluster="tencent-seoul"} [6h])`                                                                                                               | `== 1`            |

第三条最容易被忽略：Alloy 挂掉时日志静默，没有它就无法区分「真的没流量」和「采集坏了」。
窗口取 6h 而不是 10m——探针日志是 debug（不落库），低峰期几十分钟没有请求日志是合法的。
验证告警时可临时把窗口改成 10m、停掉 Alloy，确认收到邮件后改回。
告警阈值先用现状跑一周再收紧（observability.md §12 的草案是同一口径）。

## 8. 容量与成本

- Free 套餐：**50 GB/月写入**（written，Grafana 侧的计费口径，不等于本机磁盘占用）、**14 天保留**、
  查询有 100× 写入量的 fair-use 额度。按 1.6 GB/天估算，正常量级远低于上限。
- 估算（每请求 1 行、约 0.5–1 KB，见 observability.md §4.5）：

```bash
for c in $(docker ps --format '{{.Names}}' | grep '^beauty-prod-'); do
  printf '%-42s %10s bytes/24h\n' "$c" "$(docker logs --since 24h "$c" 2>&1 | wc -c)"
done | sort -k2 -n | tail -20
```

- 超限时先按顺序收紧：① `LOG_LEVEL=warn`（全局或单服务，`<PREFIX>__LOG_LEVEL`）；
  ② `ACCESS_LOG_ENABLED=false`（网关/高流量服务）；③ Alloy 侧 `stage.drop` 丢掉指定事件；
  ④ 某服务用 `stage.sampling { rate = 0.2 }` 降采样。
- 超出免费额度后写入会被限流（429），日志出现缺口；需要保留时升级 Pro 或接受缺口。
- 14 天保留是 Free 的硬限制：事故复盘、审计要看更早的日志，必须依赖本机 `json-file` 轮转或另建归档。

## 9. 运维

| 场景        | 操作                                                                                                                                                            |
| ----------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 改采集配置  | 编辑 `alloy/config.alloy` → `docker compose ... --profile logs restart alloy`（无需重启业务）                                                                   |
| 升级 Alloy  | 改 compose 的 `ALLOY_IMAGE_TAG`（默认 `v1.22.0`）→ `--profile logs pull alloy` → `up -d alloy`                                                                  |
| 轮换 token  | 改 `env/alloy.env` → 单文件 sops 加密到 `env.enc/alloy.env` 并提交 → `env-bootstrap.sh --provider sops` → `--profile logs up -d alloy` → 确认有数据后删旧 token |
| 临时停用    | `--profile logs rm -sf alloy`；同时删除 `env.enc/alloy.env` 并提交（只删明文 `env/alloy.env` 会被下次渲染还原）                                                 |
| 新服务      | 无需改 Alloy：同一 compose 项目的容器自动被发现（排除清单只有 `alloy`/`caddy`）                                                                                 |
| 换机器/迁移 | 下发 age 私钥 + `env-bootstrap.sh --provider sops` 渲染即可；`alloy-data` 卷只存读取进度，丢了会从新日志开始，不重发历史                                        |

命令模板（在 `deploy/tencent` 目录）：

```bash
DC=(docker compose -f docker-compose.cvm.yml --env-file env/platform.env --env-file release.env --profile logs)
"${DC[@]}" ps alloy
"${DC[@]}" logs --tail=100 alloy
"${DC[@]}" restart alloy
```

## 10. 可选：Caddy 访问日志

Caddy 已把访问日志以 JSON 写到容器内 `/data/access.log`（`deploy/tencent/Caddyfile` 的 `log` 块，
20MiB×5 轮转）。需要「接入层视角」（`$remote_addr`、`$upstream_*` 的等价字段）时：

1. compose 的 `alloy.volumes` 增加 `caddy-data:/caddy-data:ro`；
2. `config.alloy` 追加：

```alloy
local.file_match "caddy" {
  path_targets = [{
    __path__  = "/caddy-data/access.log",
    service   = "caddy",
    env       = "prod",
    cluster   = "tencent-seoul",
    instance  = "app-1",
  }]
}

loki.source.file "caddy" {
  targets    = local.file_match.caddy.targets
  forward_to = [loki.process.caddy.receiver]
}

loki.process "caddy" {
  stage.json {
    expressions = {
      status  = "status",
      uri     = "request.uri",
      elapsed = "duration",
    }
  }
  stage.labels {
    values = { status = "" }
  }
  stage.structured_metadata {
    values = { uri = "" }
  }
  forward_to = [loki.write.grafana_cloud.receiver]
}
```

注意 Caddy 的 `ts` 是浮点秒，不要接 `stage.timestamp`（会因小数解析失败）；用采集时间即可。

## 11. 故障排查

| 现象                  | 原因 / 处理                                                                                                                                                  |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `ps` 里没有 alloy     | `env/alloy.env` 不存在（`env.enc/alloy.env` 缺失或未渲染），或命令没带 `--profile logs`                                                                      |
| Alloy 反复重启        | `logs alloy` 看 `sys.env` 报错：`env/alloy.env` 缺变量或权限不可读（渲染后应为 600，容器内需可读）                                                           |
| 日志里 401/403        | token 不是 `logs:write`，或 `GRAFANA_LOGS_USER` 填成了账号名而不是实例 ID                                                                                    |
| 日志里 404            | URL 少了 `/loki/api/v1/push`                                                                                                                                 |
| 日志里 429            | 超出速率/额度：看 Usage，按 §8 收紧；先确认不是某服务日志风暴                                                                                                |
| 首启出现旧日志/400    | 容器历史缓冲被重放，超过 Loki 接受窗口的批次按 4xx 丢弃（不重试），之后新日志正常；要彻底静音可在 `stage.timestamp` 后加 `stage.drop { older_than = "24h" }` |
| Explore 查不到        | 先只写 `{cluster="tencent-seoul"}` 并放大时间范围；确认数据源选的是 logs 实例                                                                                |
| 时间戳乱序            | 宿主机时钟漂移（`timedatectl` 必须 `synchronized: yes`）；或应用输出了非 ISO8601 的 `timestamp`                                                              |
| `level=""` 的条目     | uvicorn 启动/崩溃行的纯文本，非 JSON；属预期                                                                                                                 |
| 整行彩色文本/无 level | 服务的 `ENV` 没生效（只认 `<PREFIX>__ENV`），日志走的是 Console 渲染器；见 [cd-env-management.md](./cd-env-management.md) §3.1，改完重渲染 `env/` 并重启服务 |
| 采集断流但容器正常    | Alloy UI 看 `loki.write` 队列；常见为出网 443 被拦、DNS、或 Grafana Cloud 维护                                                                               |
| 内存占用高            | Alloy 限 128m；看 UI 的组件内存，批量/队列参数可调小                                                                                                         |

## 12. 验收清单

- [ ] Grafana Cloud Free Stack 已建（首尔区 `aws-ap-northeast-2`），`logs:write` token 已保存
- [ ] `.sops.yaml` 的 `alloy.env` 规则已生效，`env.enc/alloy.env` 已提交（`git log -- env.enc/alloy.env` 有记录）
- [ ] 服务器 `env-bootstrap.sh --provider sops` 能渲染出 `env/alloy.env`（600），三行凭证正确
- [ ] §5.1 curl 冒烟返回 204
- [ ] `--profile logs ps alloy` 为 `running`，日志无 401/403/429
- [ ] Explore 能查 `{cluster="tencent-seoul"}`，`service` 覆盖 10 个业务服务
- [ ] 用一条请求的 `X-Request-ID` 能串起网关与下游
- [ ] 三条告警规则 + Email 联系点已验证（窗口临时改 10m、停 Alloy 触发「采集断流」，收到邮件后改回 6h）
- [ ] Usage → Logs 记录首日 written GB
- [ ] `git status` 不含 `deploy/tencent/env/`（明文只在服务器）
