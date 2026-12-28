# 生产指标外送：Alloy → Grafana Cloud Prometheus

> 状态：**配置已落地**（2026-12-28）。服务侧零改动——`/internal/metrics` 的 Prometheus 文本
> 就是查询契约（[observability.md](./observability.md) §9.1）；Alloy 在同一个 `beauty` 网络里抓取，
> 再通过 remote write 写入 Grafana Cloud Prometheus（Mimir）。
> 范围：10 个业务服务 + API 网关共 11 个 `/internal/metrics` 端点；`eval-retention` / `migrate` 无指标。

## 1. 定位与边界

| 项         | 结论                                                                                                           |
| ---------- | -------------------------------------------------------------------------------------------------------------- |
| 数据来源   | 各服务 `GET /internal/metrics`（Prometheus 文本），内网直连，不经过公网入口                                    |
| 采集器     | 同一个 Grafana Alloy（`logs` profile）——`prometheus.scrape` + `prometheus.remote_write`                        |
| 存储       | Grafana Cloud Prometheus（Mimir）                                                                              |
| 与日志关系 | 日志走 Loki（[grafana-cloud-logs.md](./grafana-cloud-logs.md)）；指标与日志共享 `service`/`env`/`cluster` 标签 |
| 与追踪关系 | Trace 仍走 Langfuse，不上 Grafana；指标永不采样                                                                |
| 额度       | Free 套餐按 active series 计费/限额，见 Grafana Cloud **Usage → Metrics**；先看基线再扩标签                    |

指标口径不变：标签只放低基数字段，禁 `account_id`/`run_id`/原始 path；`route` 由服务端归一化模板
（`route="unmatched"` 兜底）。Alloy 只增加外部标签 `cluster="tencent-seoul"`、`env="prod"`。

## 2. 前置：Grafana Cloud 侧（一次性）

1. 打开 Grafana Cloud Stack 的 **Metrics / Prometheus** 实例页（或 Stack → Send Metrics → Prometheus），
   记下：
   - **Remote Write Endpoint**：形如 `https://prometheus-prod-xx-...grafana.net/api/prom/push`
   - **Instance ID / Username**：纯数字，**不是** Loki 的实例 ID
2. 创建写入 token（二选一）：
   - Prometheus 实例页的 "Send Metrics" 流程直接生成 token；
   - **Administration → Cloud access policies** → 新建 policy，scope 只勾 `metrics:write` → Create token。
3. 三个值落进服务器 `deploy/tencent/env/alloy.env`（只写该文件，所有服务容器看不到）：

| 变量                    | 含义                                             | 形态                                                       |
| ----------------------- | ------------------------------------------------ | ---------------------------------------------------------- |
| `GRAFANA_METRICS_URL`   | Prometheus remote write 地址                     | `https://prometheus-prod-xx-....grafana.net/api/prom/push` |
| `GRAFANA_METRICS_USER`  | Prometheus 实例 ID（数字；与 Loki 的 user 不同） | 例如 `1234567`                                             |
| `GRAFANA_METRICS_TOKEN` | `metrics:write` 的 Cloud access policy token     | `glc_` 开头                                                |

> 不要用 `logs:write` 的 token，也不要用账号 API Key。URL 少了 `/api/prom/push` 会 404。

## 3. 服务器侧：启用

与日志外送同一套 SOPS 流程（见 [cd-env-management.md](./cd-env-management.md)）：

```bash
cd /srv/beauty/deploy/tencent

# 1) 在已渲染的 env/alloy.env 追加三行（保留已有 GRAFANA_LOGS_*）
vi env/alloy.env
chmod 600 env/alloy.env

# 2) 单文件加密入库
sops --encrypt --config .sops.yaml --input-type dotenv --output-type dotenv \
  env/alloy.env > env.enc/alloy.env
git add env.enc/alloy.env && git commit -m "chore(deploy): add grafana cloud metrics credentials"

# 3) 渲染并发布
bash scripts/env-bootstrap.sh --provider sops
bash scripts/deploy.sh && bash scripts/verify.sh
```

注意：新 `config.alloy` 通过 `sys.env("GRAFANA_METRICS_*")` 读取凭据，**缺任一变量 Alloy 会启动失败**。
因此 `env.enc/alloy.env` 与 `alloy/config.alloy` 必须一起发布；Release workflow 的 `sync-config` 会同时同步
`docker-compose.cvm.yml`、`env.manifest`、`env.enc/` 与 `alloy/config.alloy`（已有部署机若尚未更新
`sync-config.sh`，先人工更新一次该脚本，见 [github-cd.md](./github-cd.md) §7.4）。先备份可回滚的 `env.enc/alloy.env`。

Alloy 不会自动重载配置，且 `config.alloy` 是单文件 bind mount——`sync-config.sh` 用 `install` + `mv`
原子替换会换 inode，`docker compose up` 不会因为挂载文件内容变化而重建容器。因此 `release.sh` 在
`switch` 阶段会对 alloy 执行 `up -d --force-recreate alloy`，确保新配置真正加载（脚本不在 `sync-config`
白名单内，`release.sh` 更新后仍需人工拷上部署机）。

## 4. 采集配置说明（`alloy/config.alloy`）

| 阶段      | 行为                                                                                                                                                                                                                                                                  |
| --------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 抓取目标  | 11 个服务：`account-service:8001`、`agent-orchestrator:8002`、`llm-gateway:8003`、`connector-service:8004`、`workspace-service:8005`、`knowledge-service:8006`、`api-gateway:8007`、`tool-service:8008`、`eval-service:8009`、`blog-service:8010`、`mcp-service:8011` |
| 路径/周期 | `GET /internal/metrics`，`scrape_interval=30s`、`scrape_timeout=10s`，`scheme=http`                                                                                                                                                                                   |
| 标签冲突  | `honor_labels=true`：指标自带的 `service` 标签优先；目标标签 `service` 仅用于 `up` 等无该标签的序列                                                                                                                                                                   |
| 写入      | `prometheus.remote_write`，Basic Auth（实例 ID + `metrics:write` token），`remote_timeout=10s`                                                                                                                                                                        |
| 外部标签  | `cluster="tencent-seoul"`、`env="prod"`                                                                                                                                                                                                                               |
| 认证开关  | 生产当前未设置 `<SERVICE>__METRICS_TOKEN`，`/internal/metrics` 在内网匿名可读；若之后启用，需在 `alloy.env` 配同值令牌，并给 `prometheus.scrape` 加 `bearer_token`，否则抓取返回 404                                                                                  |

## 5. 验证

### 5.1 Alloy 侧

```bash
cd /srv/beauty/deploy/tencent
docker compose -f docker-compose.cvm.yml \
  --env-file env/platform.env --env-file release.env \
  --profile logs ps alloy
docker compose -f docker-compose.cvm.yml \
  --env-file env/platform.env --env-file release.env \
  --profile logs logs --tail=50 alloy
```

打开 Alloy UI（`ssh -L 12345:127.0.0.1:12345 <deploy-user>@<app-host>` → `http://127.0.0.1:12345`），
Graph 中 `prometheus.scrape.services`、`prometheus.remote_write.grafana_cloud` 应无红色，
`prometheus.scrape` 的 target 健康数应为 11。

### 5.2 Grafana Cloud 侧

Explore → 数据源 `grafanacloud-<org>-prom`：

```promql
up{cluster="tencent-seoul"}                                      // 应返回 11 条，全为 1
count by (service) (up{cluster="tencent-seoul"} == 1)            // 按服务确认
sum by (service) (rate(http_requests_total{cluster="tencent-seoul"}[5m]))
histogram_quantile(0.95, sum by (le, service) (rate(http_request_duration_seconds_bucket{cluster="tencent-seoul"}[5m])))
sum by (model, direction) (rate(llm_tokens_total{cluster="tencent-seoul"}[5m]))
sum(rate(http_requests_total{cluster="tencent-seoul", status=~"5.."}[5m]))
/
sum(rate(http_requests_total{cluster="tencent-seoul"}[5m]))
```

### 5.3 额度

**Administration → Usage → Product Breakdown → Metrics** 看 active series；
首日记录一次基线，之后按周观察。超出 Free 套餐指标额度时写入会被限流/拒绝，先看 Usage 再扩抓取。

## 6. 面板与告警

最小面板已建在 Grafana Cloud 的 **Beauty** 文件夹：
**Beauty 生产服务总览**（`/d/beauty-prod-overview`，数据源 `grafanacloud-prom`）。
JSON 真源入库在 `deploy/tencent/grafana/beauty-prod-overview.json`，改面板时改 JSON 后用
Grafana 的 Import（或 `POST /api/dashboards/db`，`folderUid=beauty`）覆盖即可。

面板包含：在线服务/总 QPS/5xx 比例/P95 延迟四个概览数，服务 QPS、按服务 P95 与 5xx 比例、
网关上游 5xx 比例与 P95、`job_failures_total`、`llm_upstream_errors_total`、`llm_tokens_total`、
`llm_request_duration_seconds`、`run_outcomes_total`、`memory_sweeps_total` 与抓取目标 `up`。

### 告警（Grafana Alerting）

- 联系点：`beauty-email`（Email → `sma2lbao@qq.com`）；通知策略把文件夹 `Beauty` 的告警路由到该联系点。
- 规则组：文件夹 `Beauty` / `beauty-prod`，评估周期 60s；规则定义见
  `deploy/tencent/grafana/beauty-prod-alert-rules.json`（经 Grafana API `/api/v1/provisioning/alert-rules` 维护）。

| 规则                | uid                          | 判定                                                       | 持续 | 严重度   |
| ------------------- | ---------------------------- | ---------------------------------------------------------- | ---- | -------- |
| Beauty 5xx 比例过高 | `beauty-prod-5xx-ratio`      | 全站 5xx 比例 > 1%                                         | 5m   | warning  |
| Beauty 服务抓取失败 | `beauty-prod-target-down`    | `up{cluster="tencent-seoul"} < 1`（按 `service` 逐条触发） | 2m   | critical |
| Beauty 指标采集断流 | `beauty-prod-metrics-absent` | `absent_over_time(up{cluster="tencent-seoul"}[10m]) > 0`   | 0m   | critical |

未捕获异常这类日志语义告警仍保留 LogQL，见 [grafana-cloud-logs.md](./grafana-cloud-logs.md) §7。

## 7. 故障排查

| 现象                                   | 原因 / 处理                                                                                                                         |
| -------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| Alloy 反复重启                         | `logs alloy` 看 `sys.env` 报错：`env/alloy.env` 缺 `GRAFANA_METRICS_*`（新配置需要三个都在）或权限不可读                            |
| Alloy `sys.env` 报缺变量               | 检查 `env.enc/alloy.env` 是否已更新并渲染；确认 `env/alloy.env` 中三行齐全                                                          |
| 写入 401/403                           | token 不是 `metrics:write`；或 `GRAFANA_METRICS_USER` 填成了 Loki 实例 ID / 账号名                                                  |
| 写入 404                               | URL 少了 `/api/prom/push`，或把 Loki push URL 填进了 `GRAFANA_METRICS_URL`                                                          |
| target 全 down                         | 容器没起来 / 端口不符；在 Alloy 容器里 `wget -qO- http://account-service:8001/internal/metrics` 验证；确认 `METRICS_ENABLED` 未关掉 |
| target down 且 `/internal/metrics` 404 | 某服务设置了 `METRICS_TOKEN`，需给 scrape 加 `bearer_token`（见 §4）                                                                |
| Grafana 查不到指标                     | 先查询 `up{cluster="tencent-seoul"}`；确认数据源是 Prometheus 实例而不是 Loki；看 Alloy UI 的 remote_write 队列 / 429               |
| 指标基数暴涨                           | 检查是否有人往标签里加了 `account_id`/`run_id`/原始 path；按 observability.md §9.1 只在低基数字段上打标签                           |
| 磁盘/内存                              | Alloy 限 128m，指标抓取增加少量内存；看 UI 组件内存与 `mem_limit`                                                                   |

## 8. 验收清单

- [ ] Grafana Cloud Prometheus 实例页已给出 Remote Write Endpoint 与 Instance ID
- [ ] `metrics:write` token 已创建并保存
- [ ] `.env.example/alloy.env` 已含 `GRAFANA_METRICS_*` 占位值；`env.manifest` 的 alloy 段已登记三个键
- [ ] 服务器 `env/alloy.env` 已填真实值，`sops` 更新 `env.enc/alloy.env` 并提交
- [ ] `--profile logs ps alloy` 为 `running`，Alloy UI 两个组件无红色
- [ ] Explore 查询 `up{cluster="tencent-seoul"}` 返回 11 条且全为 1
- [ ] Beauty 文件夹下的 **Beauty 生产服务总览** 面板可打开且有数据
- [ ] Usage → Metrics 记录首日 active series
