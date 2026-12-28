# 自动化任务契约（P0-2：定时 / 单次 / 事件 / API 触发）

> 状态：**核心落地（2026-12-27）**。核心调度、触发器、事件信封、API 触发、预算/限流/队列/退避、通知与 Web `/automations` 页已落地，Web 端支持触发器完整字段编辑与 cron 预览；外部连接器事件源尚未接入（见 §15）。run 状态机与恢复语义见 [recovery.md](./recovery.md)，通知投影见 [notifications.md](./notifications.md)，审批策略见 [tool-policy.md](./tool-policy.md)，连接器见 [connector.md](./connector.md)。

## 1. 目标与非目标

**目标**：在账号内配置"到点或收到事件就执行一个任务"的自动化——一条自动化可组合多个触发器（OR），支持 cron 周期、单次定时、域事件与入站 API 调用；每次触发生成一条可追溯的 occurrence，至多创建一个 run；每次触发有 token / 金额 / 墙钟预算上限，有滚动窗口限流与并发队列；失败按指数退避，连续失败自动暂停；完成/失败进入通知，通知渠道留有扩展位。

**非目标（v1）**：

- 不做 cron 秒级（最小间隔 60 秒）、不做任意脚本/表达式作为触发条件；
- 不做外部应用事件连接器（Gmail/Slack/GitHub/Linear/Notion 等事件订阅依赖 P1-10 连接器能力；事件收件表与事件类型注册表先预留通用信封）；
- 不做第三方平台登录态 webhook 入口（API 触发器为带专用 token 的入站 HTTP，不等同于 OAuth 应用事件）；
- 不自动批准账号策略未放行的 DANGER 工具；需要人工确认时暂停自动化，不静默跳过；
- 不做自然语言创建自动化、团队共享、审批超时策略、账号级"暂停全部自动化"（分别列为后续对齐项，见 §15）；
- 不把自动化 run 写进既有对话上下文（v1 为独立 run，不带 `conversation_id`）；
- run 级失败不重试同一个 occurrence（可能重复外部副作用），等下一个触发周期；
- 不做长期目标 / 平台心跳 / 主动发现（proactive agent，单独立项）。

## 2. 概念与状态机

一个 **automation** 是账号内的一条任务配置，挂 1..N 个 **trigger**（触发器）；每个触发器独立求值。一次应触发或被跳过的结果落一条 **occurrence**；occurrence 至多关联一个 **run**。多个触发器之间为 OR：任一触发器匹配即触发一次。

### 2.1 automation.status

| 状态     | 含义           | 进入方式                                                     |
| -------- | -------------- | ------------------------------------------------------------ |
| `active` | 可被调度/触发  | 创建；用户 resume                                            |
| `paused` | 不产生新触发   | 用户 pause；连续失败 / 配额 / 需人工介入                     |
| `done`   | 单次任务已结束 | 所有 `once` 触发器均已触发、跳过或错过（且无其他启用触发器） |

- `paused_reason`：`user` / `failures` / `needs_attention` / `quota`；`active` 时为空。
- `archived_at` 非空表示归档（DELETE 语义）：从列表与调度中消失；归档会取消所有 pending/queued occurrence，running 的 run 不被打断。
- 暂停或归档**不会**取消已经在运行的 run；需要停止时由用户到 run 详情页取消。暂停会取消尚未派发的 pending/queued occurrence。

### 2.2 occurrence.status

| 状态        | 含义                                                      |
| ----------- | --------------------------------------------------------- |
| `pending`   | 已生成，等待派发；派发瞬时重试中也保持 pending            |
| `queued`    | 并发名额已满，按 `overflow_policy=queue` 排队等待运行名额 |
| `running`   | 已创建 run，run 尚未终态（可停在等待人工）                |
| `succeeded` | run `completed`                                           |
| `failed`    | 派发失败或 run `failed` / `blocked` / 超时                |
| `skipped`   | 未创建 run：错过、退避、限流、并发溢出、配额、事件链过深  |
| `cancelled` | 用户取消 run，或自动化暂停/归档时被取消                   |

`running` 的 occurrence 在 run 进入 `awaiting_confirmation` / `awaiting_input`（或 `auto_approve_plan=false` 时的 `awaiting_approval`）后保持 `running`，同时 automation 进入 `paused(needs_attention)`，等人工处理完 run 后再更新为终态。

## 3. 触发器语义

### 3.1 多触发器模型

- 一条 automation 可挂多个 trigger（默认上限 10），每个 trigger 的 `kind` 为 `cron` / `once` / `event` / `api` 之一，独立启用/停用、独立计算 `next_run_at`（仅时间类触发器）。
- 多个 trigger 之间是 OR：任一 trigger 匹配都产生各自的 occurrence；同一事件同时命中同一 automation 的多个 event trigger 时各产生一条（幂等键含 trigger_id）。
- 触发条件与时间配置保存在 trigger 行，**不放在 automation 上**；编辑一个 trigger 只重算它自己的 `next_run_at`。
- 事件类 trigger 与 API trigger 经统一事件信封进入（§4.5），连接器事件后续复用同一入口。

### 3.2 cron

- `cron_expr` 为 5 段 cron（分 时 日 月 周），`timezone` 必填 IANA 时区。
- 以 `timezone` 解释 cron、以 UTC 存储 `next_run_at`；`scheduled_for` 记录槽位的 UTC 时刻，是该 occurrence 的幂等键来源。
- 校验：语法非法、时区未知、前两次触发间隔小于 60 秒均拒绝（`automation.invalid_schedule`）。
- DST：不存在的本地时刻跳过；重复的本地时刻只触发一次（取较早的 UTC 时刻）。
- 单次触发只对应一个槽位；同一槽位在重复 tick 或重启后不会生成第二条 occurrence。

### 3.3 once

- `run_at` 为绝对时刻（UTC 存储，客户端按本地时区选择）。
- 触发或错过处理后该 trigger 停用（`enabled=false`）；automation 在不再有任何启用触发器时置 `done`，之后不会再次触发。
- 编辑 `run_at` 只对尚未触发的 once trigger 生效，并重算 `next_run_at`。

### 3.4 event

- `event_type` 白名单（事件类型注册表，v1 内置）：`run.completed.v1`、`run.failed.v1`、`run.blocked.v1`、`run.timeout.v1`、`run.cancelled.v1`。连接器事件类型由各自 provider 注册后追加。
- `event_filter` 为最多 8 个标量（string/number/bool）的键值映射，匹配事件 payload 的顶层键，所有键同时相等才算命中；空对象表示不过滤。连接器事件后续可扩展为按来源校验的强类型条件表单，底层仍是 JSON filter。
- 事件在 `run_events` 追加的同一事务写入内部事件收件表（§4.5），不依赖 `OUTBOX_ENABLED`；后台 tick 消费收件表并按 `(automation_id, trigger_id, event_id)` 幂等生成 occurrence。
- **防环**：同一 automation 不响应自己派生 run 的事件；occurrence 记录 `depth`，事件触发的 depth = 来源 run 的 occurrence.depth + 1，超过系统上限（默认 5）记为 `skipped(chain_depth)`。
- 事件载荷视为不可信输入：模板只允许白名单占位符，渲染为带标签的纯文本块，不参与指令边界判定。
- 同一 trigger 可配置 `coalesce_window_seconds`（默认 0 = 关闭）：窗口内已有该 trigger 的 `pending`/`queued` occurrence 时，新事件不再建新 occurrence，而是把事件 id 追加进该 occurrence 的 `source_event_ids` 并合并上下文；dispatch 时按冻结配置渲染事件批次（`{{payload.<key>}}` 取最新事件，`{{events.count}}` 取批次数量）。合并只对尚未派发的 occurrence 生效。

### 3.5 api（入站 HTTP 触发）

- API trigger 是每条自动化自带的专属 HTTP 入口：创建或轮换时生成一次性展示的 Bearer token（`atr_` 前缀 + 随机串），库中只存 SHA-256 哈希与可展示前缀；轮换/禁用触发器立即作废旧 token。
- 入口：`POST /api/v1/automation-triggers/{trigger_id}/fire`，按公开 API 路由透传，鉴权由 trigger token 完成（不走用户会话 Cookie）。
- 请求头：`Authorization: Bearer <trigger-token>`、`Idempotency-Key: <1..128 字符>`（必填）。
- 请求体：JSON object，序列化后 ≤ 8KB；作为不可信 payload 进入事件信封（`type = "automation.api.trigger"`，`source = "api"`，`provider_event_id = "<trigger_id>:<idempotency-key>"`）。
- 幂等：相同 idempotency key 重放返回同一事件（`duplicate: true`），不产生第二个 occurrence；相同 key 不同 payload 返回 409 `automation.idempotency_conflict`。
- 响应：202 `{event_id, duplicate}`；后续派发由 tick 异步完成，触发器停用/automation 暂停返回 409，token 无效返回 401，token 或 trigger 不存在按 404 不泄漏存在性。

### 3.6 手动触发

- `POST /automations/{id}/run` 生成一条 `manual` occurrence（幂等键带随机 id），走与定时触发相同的预算、限流、并发与派发路径；要求 automation 为 `active`，绕过失败退避，但仍受 `max_concurrent_runs` 与限流限制。

### 3.7 错过（misfire）

系统停机或 tick 落后导致槽位时间已过：

- `misfire_policy = skip`（默认）：不补跑；只留一条 `skipped` occurrence（`automation.missed`）作审计，`next_run_at` 直接推进到当前时刻之后的下一个槽位；once trigger 停用。
- `misfire_policy = fire_once`：只对最新的错过槽位补跑一次（同一 dedupe_key 保证不重复）；更早的错过槽位不落 occurrence；once trigger 停用。
- 未超过宽限窗口（默认 300 秒）的槽位按正常触发处理。

## 4. 数据模型

### 4.1 automations

| 列                                                     | 类型                    | 说明                                                          |
| ------------------------------------------------------ | ----------------------- | ------------------------------------------------------------- |
| id                                                     | String(32) PK           | UUIDMixin                                                     |
| account_id                                             | String(32)              | AccountMixin，账号隔离                                        |
| name / description                                     | String(80) / 300        | 展示名与说明                                                  |
| status / paused_reason                                 | String(16) / 24         | 见 §2.1                                                       |
| title_template / goal_template                         | String(200) / Text      | 触发时渲染为 run 的 title/goal                                |
| skill_id / model / workspace_id / repo_ref             | 可空                    | run 创建配置快照字段                                          |
| mcp_server_ids / connector_providers                   | JSON 数组               | 同 RunCreate 语义                                             |
| timeout_seconds                                        | Integer 可空            | 每次触发的墙钟预算；空表示用全局 run 超时默认                 |
| token_budget                                           | Integer 非空            | 每次触发的 token 预算上限（正数，默认取全局默认值）           |
| cost_budget_usd                                        | Numeric/浮点 可空       | 每次触发的金额预算上限；空表示不额外限制（仍受账号额度约束）  |
| max_concurrent_runs                                    | Integer                 | 默认 1，范围 1..5；同一 automation 同时运行的 occurrence 上限 |
| max_queue_depth                                        | Integer                 | 默认 0（0..50）；并发满时可排队的 occurrence 数量             |
| overflow_policy                                        | String(16)              | `skip`（默认）/ `queue`；`queue` 需要 `max_queue_depth > 0`   |
| rate_limit_max_invocations / rate_limit_window_seconds | Integer / Integer       | 滚动窗口调用上限（默认 50 次 / 3600 秒）；仅计实际派发的 run  |
| auto_approve_plan                                      | Boolean                 | 默认 true；计划完成后自动入队 `approve` job                   |
| notify_channels                                        | JSON 数组               | 默认 `["in_app"]`；v1 只接受 `in_app`，后续扩展 email/push    |
| consecutive_failures / backoff_until                   | Integer / DateTime 可空 | 失败退避状态                                                  |
| last_triggered_at                                      | DateTime 可空           | 最近一次成功派发                                              |
| archived_at                                            | DateTime 可空           | 归档标记                                                      |

索引：`(account_id, archived_at, created_at)`（列表分页）。

### 4.2 automation_triggers

| 列                                                                | 类型              | 说明                                                |
| ----------------------------------------------------------------- | ----------------- | --------------------------------------------------- |
| id / account_id                                                   | String(32)        | UUIDMixin / AccountMixin                            |
| automation_id                                                     | String(32)        | 外键 → automations.id，索引                         |
| kind                                                              | String(16)        | `cron` / `once` / `event` / `api`（`webhook` 预留） |
| enabled                                                           | Boolean           | 默认 true；只有启用触发器参与调度与匹配             |
| cron_expr / timezone                                              | String(120) / 64  | cron 专用                                           |
| run_at                                                            | DateTime(tz) 可空 | once 专用                                           |
| event_type / event_filter                                         | String(64) / JSON | event 专用                                          |
| misfire_policy                                                    | String(16)        | `skip` / `fire_once`（cron/once）                   |
| coalesce_window_seconds                                           | Integer           | event 专用；默认 0 = 不做事件合流                   |
| token_hash / token_prefix / token_created_at / token_last_used_at | 可空              | api 专用；只在创建/轮换响应里返回明文一次           |
| next_run_at                                                       | DateTime 可空     | cron/once 的下一次槽位（UTC）；其他 kind 为 null    |
| created_at / updated_at                                           | DateTime          | TimestampMixin                                      |

索引：`(enabled, next_run_at)`（到期扫描）、`(account_id, kind, event_type)`（事件匹配）、`token_hash` 唯一（api token 反查）。

### 4.3 automation_occurrences

| 列                          | 类型                    | 说明                                                      |
| --------------------------- | ----------------------- | --------------------------------------------------------- |
| id / account_id             | String(32)              | UUIDMixin / AccountMixin                                  |
| automation_id               | String(32)              | 外键 → automations.id                                     |
| trigger_id                  | String(32) 可空         | 外键 → automation_triggers.id；manual 为 null             |
| trigger_source              | String(16)              | `cron` / `once` / `event` / `api` / `manual`              |
| dedupe_key                  | String(160)             | 幂等键，见下                                              |
| scheduled_for               | DateTime 可空           | 槽位 UTC 时刻；event/api/manual 为 null                   |
| title / goal                | String(200) / Text      | 创建 occurrence 时按当时模板渲染冻结                      |
| run_config                  | JSON                    | 创建时冻结的 run 配置快照（skill/model/预算/超时/审批等） |
| source_event_ids            | JSON 数组               | event/api 来源事件 id；coalesce 时含多个                  |
| depth                       | Integer                 | 事件链深度，默认 0                                        |
| status                      | String(16)              | 见 §2.2                                                   |
| run_id                      | String(32) 可空         | 至多一个 run；索引反查                                    |
| attempts / next_attempt_at  | Integer / DateTime 可空 | 派发重试次数与下次可尝试时刻                              |
| error_code / error_message  | String(64) / Text 可空  | 跳过或失败的可读原因                                      |
| dispatched_at / finished_at | DateTime 可空           |                                                           |

唯一约束 `(account_id, automation_id, trigger_id, dedupe_key)`；索引 `(status, next_attempt_at)`、`(automation_id, created_at)`、`(run_id)`、`(automation_id, status, queued_at)`（队列与限流统计）。

幂等键：

| 来源      | dedupe_key                                 |
| --------- | ------------------------------------------ |
| cron      | `schedule:<scheduled_for 的 UTC ISO 时间>` |
| once      | `once:<run_at 的 UTC ISO 时间>`            |
| event/api | `event:<automation_event.id>`              |
| manual    | `manual:<随机 uuid>`                       |
| 错过审计  | `misfire:<首个错过槽位 UTC ISO>`           |

### 4.4 runs 新增列

| 列                                              | 说明                                                                   |
| ----------------------------------------------- | ---------------------------------------------------------------------- |
| `source_automation_id` / `source_occurrence_id` | 弱引用，可空；用于展示来源与防环，**不加外键**（沿用 SQLite 加列惯例） |
| `token_budget`                                  | 可空；非空时覆盖全局 `RUN_TOKEN_BUDGET`，按 run 全生命周期累计         |
| `cost_budget_usd`                               | 可空；非空时按 run 累计成本检查                                        |
| `auto_approve_plan`                             | Boolean 默认 false；为 true 时计划通过后自动入队 `approve`             |

### 4.5 automation_events（通用事件信封 / 内部收件表）

| 列                | 类型            | 说明                                                                          |
| ----------------- | --------------- | ----------------------------------------------------------------------------- |
| id                | String(32) PK   | 内部事件复用 `RunEvent.id`；api 事件新生成                                    |
| account_id        | String(32)      | 账号隔离                                                                      |
| source            | String(16)      | `internal` / `api` / `connector` / `webhook`（后两者预留）                    |
| provider_event_id | String(200)     | 来源侧去重 id；internal = RunEvent.id；api = `<trigger_id>:<idempotency-key>` |
| event_type        | String(100)     | 事件类型；api = `automation.api.trigger`                                      |
| source_run_id     | String(32) 可空 | internal 事件的来源 run                                                       |
| target_trigger_id | String(32) 可空 | api 事件的目标 trigger；internal/connector 为 null                            |
| payload           | JSON            | 事件载荷（api ≤ 8KB；internal 取 run 事件 payload）                           |
| created_at        | DateTime        | TimestampMixin                                                                |
| processed_at      | DateTime 可空   | 调度器回填                                                                    |

唯一约束 `(account_id, source, provider_event_id)`；索引 `(processed_at, created_at, id)`。已处理行按保留期清理（默认 30 天）。投递语义是"至少处理一次 + 下游幂等"：崩溃后重放同一事件不会产生第二条 occurrence。

## 5. 调度与幂等

### 5.1 与现有 jobs 表的关系

- 现有 `jobs` 表语义是"某个 run 的图动作"（`run_id` 非空、按 run 分组、lease + 重试），不承载全局定时语义；调度 tick 不伪装成 job，而是与通知 sweeper / memory sweeper 同构的常驻循环。
- 自动化派发仍**复用 jobs 表**：occurrence 创建 run 后在同一事务 `jobs_service.enqueue(session, account_id, "plan", run.id)`，后续规划/执行/恢复完全走现有 `jobs_worker` 的 lease、重试与恢复路径。
- occurrence 的派发退避与 run 的执行重试是两层：前者保证"一次触发至多建一个 run"，后者允许同一 run 的图动作重放；两层互不混用。

### 5.2 tick 顺序

每个 tick（默认 5 秒，`automation_tick_interval_seconds`）按下列顺序执行，单轮批量上限默认 50：

1. **生成到期 occurrence**：取 `enabled=true`、`next_run_at <= now` 且所属 automation 为 active、未归档的 cron/once trigger，按 `next_run_at` 升序；在事务内计算槽位、按 misfire 策略写 occurrence（唯一约束兜底）、把该 trigger 的 `next_run_at` 推进到 after-now 的下一槽位（once 停用）。同一槽位重复 tick 由唯一约束吸收。
2. **消费事件收件表**：取 `processed_at IS NULL` 的 `automation_events`（按 `created_at, id`）；`target_trigger_id` 非空时只匹配该 api trigger，否则匹配本账号所有 enabled 的 event trigger（`event_type` + `event_filter`）；通过防环检查后写 pending occurrence（dedupe_key = 事件 id）；逐条回填 `processed_at`。匹配或写入失败只记日志、不回填，下一 tick 重试。
3. **解锁队列**：对每个 active 且未归档的 automation，若 `running` 数小于 `max_concurrent_runs`，按创建时间把 `queued` occurrence 依次转为 `pending`（每次最多补足空余名额）。
4. **派发 pending occurrence**：取 `status=pending AND (next_attempt_at IS NULL OR <= now)`；按 §6 的检查顺序认领并创建 run；同一事务把 occurrence 从 pending 置为 running 并写入 run_id。事务失败则一起回滚，下一 tick 重试。
5. **同步 running occurrence**：按 `run_id` 批量读 run 状态（只读，不复用 ORM 旧对象）：终态映射、等待人工的暂停、失败计数与退避、通知。映射幂等，可重复执行。
6. **清理**：删除超过保留期的终态 occurrence（默认 90 天）与已处理事件（默认 30 天）。

### 5.3 多副本与崩溃安全

- 所有写都依赖数据库约束与条件迁移：槽位/事件/API 幂等键唯一；`UPDATE ... SET status='running' WHERE id=? AND status='pending'`（PG 侧配合 `SELECT ... FOR UPDATE SKIP LOCKED`）；`processed_at` 同样条件回填。
- 调度器崩溃在任何一步：未提交事务回滚，下一 tick 重算同一槽位/事件，由唯一约束保证不会重复建 run；`next_run_at` 推进与 occurrence 写入同事务，不出现"槽位丢了也推进了"。
- 不需要全局咨询锁；两个副本同时 tick 的最坏结果是重复计算与一次无效写入（唯一约束挡掉），延迟不变。
- run 创建与 occurrence 状态更新在同一事务提交（SQLite 与 PG 均如此）；不存在"run 建了但 occurrence 还是 pending 导致再建一次"的窗口。

## 6. 派发语义

按顺序检查（命中即写结果并停）：

1. automation 已归档/非 active（含 tick 中途被 pause）：occurrence → `cancelled`（`automation.not_active`）。
2. 失败退避窗口内（`consecutive_failures > 0 AND now < backoff_until`）：occurrence → `skipped`（`automation.failure_backoff`）。
3. 限流：统计该 automation 在最近 `rate_limit_window_seconds` 内已派发的 run 数（`dispatched_at >= now - window`）；达到 `rate_limit_max_invocations` → occurrence → `skipped`（`automation.rate_limited`），不单独通知。
4. 并发：该 automation 处于 `running` 的 occurrence 数 ≥ `max_concurrent_runs`：
   - `overflow_policy=queue` 且当前 `queued` 数小于 `max_queue_depth` → occurrence → `queued`，等空出运行名额后再派发；
   - 否则 occurrence → `skipped`（`automation.overlap`），不记失败。
5. 配额：`create_run` 的账号月度 token/并发闸返回 `quota.monthly_tokens_exceeded` 或 `quota.concurrent_runs_exceeded` → occurrence → `skipped`（错误码原样落库），automation 置 `paused(quota)` 并发通知；不重试、不记失败。
6. 配置不可用（skill 已删除、模型不在可用列表、workspace 失效等）：occurrence → `failed`（错误码落库），automation 立即 `paused(failures)` 并发通知（配置性问题不会自愈）。
7. 其他瞬时错误（数据库争用、依赖服务抖动）：occurrence 保持 `pending`，`attempts += 1`，`next_attempt_at = now + backoff`；达到 `automation_dispatch_max_attempts` 后转 `failed` 并记一次失败（进入退避/自动暂停判定）。
8. 成功：创建 run（goal/title 取 occurrence 渲染结果，配置取 `run_config`，`source_*`、`token_budget`、`cost_budget_usd` 写入），入队 `plan` job，occurrence → `running`（`dispatched_at` 写入），automation 记录 `last_triggered_at`。

`queued` 的 occurrence 在解锁后仍走同一组检查（退避、限流、配额等），命中则按对应规则处理。

### 6.1 计划自动批准

- `auto_approve_plan=true` 的 run：`plan` job 完成后，若 run 停在 `awaiting_approval`，worker 在同一事务入队现有 `approve` job（payload 标 `auto: true`），随后走既有 approve 执行路径，不需要在线用户点击。
- `auto_approve_plan=false`：计划完成后停在 `awaiting_approval`，按 §7 的"需人工介入"处理。

### 6.2 每次触发的预算

- **token 预算**：以 `runs.token_budget` 为准，按**该 run 全生命周期累计**（plan、approve、resume、重试各段用量事件之和）在每次模型调用前检查；超出时沿用 `TokenBudgetExceeded` 路径把 run 置 `failed` 并写 `run.failed.v1`，occurrence 记失败。检查发生在调用前，最多超出一个模型调用的用量（软上限）。
- **金额预算**：`cost_budget_usd` 非空时按同样口径累计 `run.usage.v1` 的 `cost_usd`；在调用前检查（沿用用量边界），超出时 run 失败并带 `cost_budget_exceeded` 原因。模型价目缺失（未计价）时按 0 计，不把未知成本当超限。
- **墙钟预算**：`timeout_seconds` 写入 run 的显式超时，沿用现有 timeout sweeper（超时转 `failed` + `run.timeout.v1`）。空值使用全局 `run_timeout_seconds`。
- 账号级月度配额与并发闸仍是最高层约束，在 `create_run` 前执行；触发预算不能绕过账号配额。

## 7. 失败、退避与人工介入

### 7.1 运行结果映射

| run 终态 / 中间态                                | occurrence     | automation 行为                                                   |
| ------------------------------------------------ | -------------- | ----------------------------------------------------------------- |
| `completed`                                      | `succeeded`    | `consecutive_failures = 0`，`backoff_until = null`                |
| `failed` / `blocked` / 超时                      | `failed`       | `consecutive_failures += 1`，计算 `backoff_until`；达上限自动暂停 |
| `cancelled`                                      | `cancelled`    | 不计失败、不重置成功计数                                          |
| `awaiting_confirmation` / `awaiting_input`       | 保持 `running` | 置 `paused(needs_attention)` 并发通知；run 处理完由同步步骤收尾   |
| `awaiting_approval`（`auto_approve_plan=false`） | 保持 `running` | 同上                                                              |

### 7.2 失败退避

- 失败退避：`backoff_until = finish_at + min(base * 2^(n-1), cap)`，默认 base 300 秒、cap 6 小时；`n` 为当前连续失败数（重置后重新从 5 分钟起）。
- 退避窗口内到期的槽位写 `skipped(automation.failure_backoff)`，不派发；窗口结束后的首个槽位正常尝试（成功即清零计数）。event/api 触发在退避窗口内命中也按 skipped 落 occurrence（不建 run）。
- 连续失败达到 `automation_max_consecutive_failures`（默认 5）→ automation `paused(failures)`，发一条 `automation.status` 通知；此后不再产生新触发，直到用户 `resume`。
- `resume` 清零 `consecutive_failures` 与 `backoff_until`，清空 `paused_reason`，`paused_reason=needs_attention` 时还要求没有仍停在 `awaiting_*` 的关联 run，否则返回 409 并携带 run_id。

### 7.3 派发重试

- 仅"run 尚未创建"的瞬时失败重试（§6 第 7 步）；指数退避 base 60 秒、cap 1800 秒，默认最多 3 次。
- 重试耗尽转 `failed` 后记一次失败，进入 §7.2 的退避/暂停流程。
- run 已创建后的失败不重跑同一 occurrence；下一次触发是新 occurrence、新 run。

## 8. 通知与触达

- run 产生后：`completed` / `failed` / `blocked` / `awaiting_confirmation` / `awaiting_input` / `cancelled` 继续由现有 `run.status` 投影写入通知（[notifications.md](./notifications.md)），链接指向 run；自动化 run 的标题来自渲染后的 `title_template`，用户能看出是哪个自动化。
- 自动化特有事件写 `kind = automation.status`，dedupe_key 保证幂等，payload 带 `automation_id` / `trigger_id` / `occurrence_id` / `run_id` / `error_code` / `channels`，`to_path = /automations?automation=<id>`：
  - 派发重试耗尽或配置性失败：`dispatch:<occurrence_id>`，tone=danger；
  - 自动暂停（failures / needs_attention / quota）：`pause:<occurrence_id>:<paused_reason>`，tone=warning（needs_attention 时可与 run 通知并存，但指向不同页面）；
  - once 错过或 misfire 处理：`missed:<trigger_id>:<run_at>`，tone=warning。
- skipped（overlap、rate_limited、failure_backoff）不通知，避免高频 cron / 事件刷屏；在 occurrence 列表可见。
- 渠道抽象：automation `notify_channels` 默认 `["in_app"]`，v1 只写站内通知（`notifications` 表）；外部渠道（Web Push / 邮件 / Slack 等）在 P1-9 / P1-10 落地后按同一通知行 fan-out，不在本契约 v1 范围内。

## 9. API

前缀 `/api/v1/automations`，账号隔离，未登录 401；跨账号一律 404。触发器作为 automation 的子资源管理。

| 方法   | 路径                                                   | 语义                                                                                                                                             |
| ------ | ------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| POST   | `/automations`                                         | 创建；body 含 `triggers`（1..10 个）；返回 AutomationRead（含触发器列表与 `next_run_at`），API trigger 的明文 token 在 `trigger_tokens` 返回一次 |
| GET    | `/automations`                                         | 列表，排除归档；`status` 过滤、`limit` 1..100、`cursor` 游标分页                                                                                 |
| GET    | `/automations/{id}`                                    | 详情（含触发器列表与最近 occurrence 摘要）                                                                                                       |
| PATCH  | `/automations/{id}`                                    | 局部更新任务配置与策略；`triggers` 走子资源                                                                                                      |
| DELETE | `/automations/{id}`                                    | 归档：取消 pending/queued occurrence，running 保留                                                                                               |
| POST   | `/automations/{id}/pause`                              | 置 `paused(user)`，取消 pending/queued                                                                                                           |
| POST   | `/automations/{id}/resume`                             | 回到 active；needs_attention 仍有挂起 run 时 409                                                                                                 |
| POST   | `/automations/{id}/run`                                | 手动生成一条 occurrence（需 active，返回 202 + occurrence）                                                                                      |
| POST   | `/automations/{id}/triggers`                           | 新增触发器；返回 TriggerRead；api trigger 额外返回一次性明文 token                                                                               |
| PATCH  | `/automations/{id}/triggers/{trigger_id}`              | 更新触发器（启用/停用、时间、条件、misfire、coalesce）；重算 next_run_at                                                                         |
| DELETE | `/automations/{id}/triggers/{trigger_id}`              | 删除触发器（至少保留一个，最后一个随 automation 归档一起处理）；取消其 pending/queued                                                            |
| POST   | `/automations/{id}/triggers/{trigger_id}/rotate-token` | 轮换 api trigger 的 token，旧 token 立即失效；返回新明文一次                                                                                     |
| GET    | `/automations/{id}/occurrences`                        | 触发历史倒序分页，含 status/trigger_id/run_id/error                                                                                              |
| POST   | `/automations/preview`                                 | 校验 cron/时区并返回未来 5 次触发时间（UTC），无副作用                                                                                           |
| POST   | `/api/v1/automation-triggers/{trigger_id}/fire`        | 公开 API 入口（Bearer trigger token + Idempotency-Key，见 §3.5）                                                                                 |

请求要点：

- 创建/更新时 trigger 的 `kind` 与其字段必须一致（cron 需 `cron_expr`+`timezone`，once 需 `run_at`，event 需 `event_type`，api 无可填字段）；不匹配返回 400。
- `goal_template` 必填，≤ 20000 字符；`title_template` 必填，≤ 200 字符；占位符白名单见 §3.4，未知占位符 400 `automation.invalid_template`。
- `token_budget` 必填正数（≥ 1000、≤ 10_000_000），默认取 `automation_default_token_budget`；`cost_budget_usd` 可空，>0；`timeout_seconds` 可空，范围 0..604800（0 沿用 run 的"关闭超时"语义需与 RunCreate 对齐，实际以 RunCreate 校验为准）。
- `max_queue_depth` 0..50；`overflow_policy=queue` 时要求 `max_queue_depth > 0`；`rate_limit_max_invocations` ≥ 1，`rate_limit_window_seconds` ≥ 60。
- `notify_channels` 只接受 `["in_app"]`（v1）；空数组 400。
- 触发器数量上限默认 10；每个账号非归档 automation 上限默认 50，超限 429 `automation.limit_exceeded`。
- 功能总开关 `automations_enabled=false` 时，所有自动化端点返回 409 `automation.disabled`（API fire 入口按 404 隐藏）。

## 10. 前端（/automations）

- 路由 `/automations` + 控制台侧栏入口；能力拆到 `features/automations/`，数据层 `use-automations-model.ts`，API 客户端 `lib/automations-api.ts`。
- 列表：名称、触发摘要（多 trigger 选一展示 + "+N"；cron 人类可读 + 时区 / 单次时间 / 事件类型 / API）、状态徽标与暂停原因、下次触发相对时间、最近结果；操作：立即运行、暂停/恢复、编辑、归档。
- 新建/编辑抽屉：名称/描述、**触发器编辑器**（可添加多个，OR 提示；cron 表达式 + 时区 + 服务端预览；单次日期时间；事件类型 + 可选键值过滤；API 类型保存后显示一次性 token 与调用示例，支持轮换；每条 trigger 独立启用/停用）、任务内容（标题/目标模板 + 可选 skill/model/workspace）、执行策略（token 预算、金额预算、超时、并发/排队溢出、事件合流窗口、滚动窗口限流、计划自动批准开关与说明文案）。
- 详情抽屉：状态与暂停原因、失败退避截止时间、resume 按钮、「立即运行」按钮、触发器列表（含 token 前缀与轮换）、occurrence 时间线（状态 chip、触发时间、trigger 类型、run 链接、错误信息、分页）。
- 数据刷新：页面可见时 `refetchInterval` 10–15 秒兜底；操作后失效对应 query；通知点击 `/automations?automation=<id>` 自动打开详情。不新增独立 SSE 流。
- 等待人工的自动化展示阻断提示（run 链接 + 「恢复」按钮禁用说明），直到 run 终态并同步完成。

## 11. 配置

均在 `AGENT_ORCHESTRATOR__` 前缀下，测试固定钉住所有开关（零网络/零调度副作用）：

| 键                                             | 默认     | 说明                                  |
| ---------------------------------------------- | -------- | ------------------------------------- |
| `AUTOMATIONS_ENABLED`                          | `true`   | 功能总开关；关闭时路由返回 409        |
| `AUTOMATION_TICK_INTERVAL_SECONDS`             | `5.0`    | 调度循环间隔；<=0 关闭调度循环        |
| `AUTOMATION_BATCH_LIMIT`                       | `50`     | 每轮每类处理条数上限                  |
| `AUTOMATION_MISFIRE_GRACE_SECONDS`             | `300`    | 槽位宽限窗口                          |
| `AUTOMATION_DISPATCH_MAX_ATTEMPTS`             | `3`      | 派发瞬时失败重试次数                  |
| `AUTOMATION_DISPATCH_BACKOFF_BASE_SECONDS`     | `60`     | 派发重试退避基数                      |
| `AUTOMATION_DISPATCH_BACKOFF_MAX_SECONDS`      | `1800`   | 派发重试退避上限                      |
| `AUTOMATION_FAILURE_BACKOFF_BASE_SECONDS`      | `300`    | 连续失败退避基数                      |
| `AUTOMATION_FAILURE_BACKOFF_MAX_SECONDS`       | `21600`  | 连续失败退避上限（6 小时）            |
| `AUTOMATION_MAX_CONSECUTIVE_FAILURES`          | `5`      | 自动暂停阈值                          |
| `AUTOMATION_DEFAULT_TOKEN_BUDGET`              | `100000` | 创建未显式指定时的每次触发 token 预算 |
| `AUTOMATION_DEFAULT_RATE_LIMIT_MAX`            | `50`     | 滚动窗口调用上限默认值                |
| `AUTOMATION_DEFAULT_RATE_LIMIT_WINDOW_SECONDS` | `3600`   | 滚动窗口秒数默认值                    |
| `AUTOMATION_MAX_CONCURRENT_RUNS_DEFAULT`       | `1`      | 新建默认并发上限                      |
| `AUTOMATION_MAX_TRIGGERS_PER_AUTOMATION`       | `10`     | 每条自动化触发器数量上限              |
| `AUTOMATION_MAX_PER_ACCOUNT`                   | `50`     | 每账号非归档 automation 上限          |
| `AUTOMATION_MAX_CHAIN_DEPTH`                   | `5`      | 事件触发链深度上限                    |
| `AUTOMATION_EVENT_PAYLOAD_MAX_BYTES`           | `8192`   | API/外部事件 payload 字节上限         |
| `AUTOMATION_OCCURRENCE_RETENTION_DAYS`         | `90`     | 终态 occurrence 保留期                |
| `AUTOMATION_EVENT_RETENTION_DAYS`              | `30`     | 已处理事件保留期                      |

## 12. 不变量

1. 一条 occurrence 至多对应一个 run；`run_id` 一经写入不再改变。
2. 同一 `(account_id, automation_id, trigger_id, dedupe_key)` 至多一条 occurrence；同一 `(account_id, source, provider_event_id)` 至多一条事件；槽位/事件/API 重放不产生新 run。
3. occurrence 的标题、目标与执行配置在创建时冻结；编辑 automation/trigger 只影响新触发，归档/暂停只取消 pending/queued（删除 trigger 仅取消该 trigger 的 pending/queued）。
4. 定时槽位钉在 UTC；编辑 trigger 只重算该 trigger 未来的 `next_run_at`，不改历史 occurrence。
5. 失败退避、限流、并发/队列上限与账号配额在任何派发前判定；skipped/queued 不占 run、不扣预算。
6. 需人工确认的 run 不让自动化继续产生新触发（暂停）；不自动放行未授权 DANGER 工具。
7. 事件触发只消费本账号事件；同一 automation 不响应自身派生 run 的事件，链深有上限；API trigger token 只存哈希，明文仅创建/轮换时返回一次。
8. 多个触发器互相独立、OR 关系；停用或删除一个 trigger 不影响同 automation 的其他 trigger。
9. 通知是幂等投影：同一 occurrence 的终态/失败/暂停通知只落一行；丢通知可由扫表重建。

## 13. 错误码

| 场景                         | code                                                   | HTTP / 落库           |
| ---------------------------- | ------------------------------------------------------ | --------------------- |
| 功能关闭                     | `automation.disabled`                                  | 409（fire 入口 404）  |
| automation 不存在/跨账号     | `automation.not_found`                                 | 404                   |
| trigger 不存在/跨账号        | `automation.trigger_not_found`                         | 404                   |
| occurrence 不存在/跨账号     | `automation.occurrence_not_found`                      | 404                   |
| cron 非法/时区未知/间隔过小  | `automation.invalid_schedule`                          | 400                   |
| 触发器字段与 kind 不一致     | `automation.invalid_trigger`                           | 400                   |
| 触发器数量超限               | `automation.trigger_limit_exceeded`                    | 400 / 429             |
| 事件类型不在白名单           | `automation.invalid_event_type`                        | 400                   |
| event_filter 非法/过大       | `automation.invalid_event_filter`                      | 400                   |
| 模板占位符非法               | `automation.invalid_template`                          | 400                   |
| 账号 automation 数超限       | `automation.limit_exceeded`                            | 429                   |
| 非 active 状态被 pause/run   | `automation.not_active`                                | 409                   |
| needs_attention 仍有挂起 run | `automation.needs_attention`                           | 409（details.run_id） |
| API token 无效/已轮换        | `automation.invalid_token`                             | 401                   |
| 缺少或非法 Idempotency-Key   | `automation.idempotency_key_required`                  | 400                   |
| 同 key 不同 payload          | `automation.idempotency_conflict`                      | 409                   |
| API payload 非法/过大        | `automation.invalid_payload`                           | 400                   |
| 配额拦截                     | `quota.*`（原样）                                      | occurrence.error_code |
| 并发重叠/排队溢出            | `automation.overlap`                                   | occurrence.error_code |
| 限流                         | `automation.rate_limited`                              | occurrence.error_code |
| 退避 / 错过                  | `automation.failure_backoff` / `automation.missed`     | occurrence.error_code |
| 事件链过深 / 自触发          | `automation.chain_depth` / `automation.self_trigger`   | occurrence.error_code |
| 派发配置性失败               | `automation.run_create_failed` / 原 skill/model 错误码 | occurrence.error_code |

## 14. 测试与验收

**单元测试**

- cron 计算：基本槽位、UTC/Asia/Shanghai、DST 跳过与重复时刻只触发一次、最小间隔拒绝、非法表达式；preview 返回未来 5 次。
- once：到期触发、错过 skip/fire_once、触发后 trigger 停用且 automation 无启用触发器时 done。
- 多触发器：同一 automation 多 trigger OR 均能触发；单 trigger 停用/删除不影响其他；槽位/事件幂等键含 trigger_id。
- 模板渲染：白名单占位符、payload 路径占位符、未知占位符拒绝、事件载荷转义/长度截断；合并事件用最新 payload、`events.count` 正确。
- event_filter：空匹配、多键 AND、标量类型、非法键/数量拒绝；api 事件只路由到目标 trigger。
- 状态映射：§7.1 全表；退避序列与自动暂停阈值；resume 重置；queued 解锁。

**服务层测试（SQLite 文件库，零网络）**

- tick 重复执行不重复触发；模拟崩溃（事务未提交）后重试无副作用；唯一约束与条件认领模拟双副本。
- 派发检查顺序：限流（滚动窗口计数）、并发溢出 skip / queue、队列深度满、退避、配额、配置错误、瞬时重试。
- 同步：run completed 清零失败；failed/blocked 累加并退避；cancelled 中性；awaiting_confirmation 暂停(needs_attention)且 resume 返回 409。
- 事件：终态事件在白名单内落收件表（不依赖 outbox 开关）；多 trigger 匹配与过滤；重放幂等；自触发与链深上限；coalesce 合并窗口。
- API frame：token 哈希/校验/轮换/旧 token 失效；Idempotency-Key 重放与冲突；payload 大小校验；停用/暂停拒绝；事件进收件表并触发目标 trigger。
- 预算：`token_budget` / `cost_budget_usd` 跨多次图调用累计并在下一次模型调用前中止；墙钟超时映射失败；空预算回落既有行为不变。
- 计划自动批准：`auto_approve_plan=true` 的 run 由 worker 自动入队 approve；false 停 awaiting_approval 并暂停 automation。
- 通知：automation.status 各类事件落表且幂等；run.status 已有通知不受影响；归档/暂停只取消 pending/queued。
- 迁移：升级/降级可逆，新表与 runs 新列存在；alembic check 通过。

**API 与前端测试**

- CRUD、触发器子资源、PATCH、pause/resume/run、rotate-token、occurrences 分页、preview、fire 入口；跨账号 404；功能关闭 409；各 400/401/409 校验。
- Web：API 客户端类型、多触发器编辑器与校验、cron 预览、API token 一次性展示/轮换、列表状态与操作、occurrence 时间线、通知跳转打开详情。

**验收**

1. 创建「每分钟」cron，tick 间隔内产生一条 occurrence 与一个 run，重复 tick/重启不重复建 run。
2. 同一 automation 挂 cron + event 两个 trigger，两者独立触发；停用其中一个，另一个不受影响。
3. 单次定时只触发一次；停机错过按 `misfire_policy` 呈现 skip 或 fire_once。
4. 让某 run 终态 `completed.v1` 触发下游 automation；重放事件不产生第二个 run；自触发/深链被拦。
5. 通过 API trigger 以 Bearer token + Idempotency-Key 触发；重放同 key 不新建 run；轮换 token 后旧 token 401。
6. 超 token/金额预算或超时后 run 失败、occurrence 失败、通知出现；连续失败进入退避并在阈值处自动暂停。
7. 首次失败后 5 分钟内到期的槽位被 skip，窗口结束后恢复尝试；成功清零。
8. 并发满时 overflow=skip 记 overlap；overflow=queue 且队列有空间时 occurrence 进入 queued，run 结束后自动解锁派发；队列满按 overlap 跳过。
9. 一小时窗口内超过限流上限后的 occurrence 记 `rate_limited`，不建 run；窗口滑过后恢复。
10. run 停在 `awaiting_confirmation` 时自动化暂停并通知，确认/取消 run 并 resume 后才继续。
11. 账号月度配额耗尽时 occurrence 以 quota 跳过、automation 暂停(quota)，不会反复重试刷屏。

## 15. 后续对齐项（非 v1）

以下是主流 cloud agent 已验证、但不在本契约 v1 落地范围的能力，明确留作后续或依赖链路，避免实现时遗漏扩展位：

- **连接器事件源**：Gmail / Slack / GitHub / Linear / Notion 等事件订阅依赖 P1-10 连接器能力；provider 注册事件类型与条件架构后，复用 §4.5 通用事件信封，不新建调度链路。
- **自然语言创建**：通过对话/Agent 工具创建或修改 automation（例如 `automation_create` 工具），复用本契约的校验与渲染。
- **团队共享与权限**：账号级共享、只读/编辑角色、管理员启停控制；依赖组织/成员模型（roadmap 暂不跟进）。
- **审批超时与工具权限档**：审批等待的过期/自动取消策略、按 automations 的工具授权白名单；当前由账号 `approval_policies` + `needs_attention` 暂停兜底。
- **外部渠道触达**：Web Push / 邮件 / Slack 等，依赖 P1-9 通知到达与连接器；`notify_channels` 与通知 payload 已预留。
- **账号级暂停全部自动化**：一键 kill switch。
- **长期目标 / 平台心跳 / 主动发现**：proactive agent 能力，属于独立机制，不伪装成 cron。

## 16. 残余风险

- 调度依赖数据库时钟与 tick 频率：tick 落后超过宽限窗口会按 misfire 处理，不保证"每槽位必执行"。
- 退避与跳过只在 tick 时生效；停机期间发生的失败/退避序列在恢复后按当前时刻计算。
- 预算为调用前软上限：单次模型调用可能超过剩余 token / 金额预算；费用受模型价目与缓存口径影响。
- 事件范围 v1 仅限本账号 run 终态事件与 API trigger；跨服务/外部应用事件依赖连接器扩展，事件 payload 校验和条件能力随之演进。
- 自动批准仅覆盖计划闸；DANGER 工具仍受账号 `approval_policies` 限制，未放行即暂停等人工确认，可能出现"配置对了但无人值守卡住"的预期内阻塞。
- run 级失败不重试同一 occurrence，外部副作用最多发生一次（不含 run 自身的图级重试）；派发重试只保证"至多一个 run"。
- 事件突发合流只对未派发 occurrence 生效，窗口边界取决于 tick 粒度。
- 通知沿用现有投影与 SSE 口径；长时间宕机后 run.status 通知可能缺失（existing lookback），automation.status 由 occurrence 同步重建。
- 归档为软删；occurrence 审计数据按保留期清理，不提供永久留存。
- Web 首版触发器管理只支持启停、删除、按默认参数新增与 API token 轮换；触发器完整字段编辑与 cron 预览按钮待补（后端 PATCH/preview 已具备）。
