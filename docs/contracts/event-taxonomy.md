# 事件分类学:thread / turn / item(P1-D)

> 状态:**已落地(2026-10-28)**,需求来自 P1-D
> 「事件分类学(thread/turn/item,plan 一等 item)」。本文是**事件分类契约的唯一真源**:
> 事件 payload、kind/phase 语义、plan 版本化、投影与渲染规则都以本文为准。

## 1. 为什么

此前 run 的事件是**扁平流水**:`run.planned.v1` / `run.tool.called.v1` /
`run.todo.updated.v1` / `token.delta.v1` / `run.step.v1` 各自为政,没有统一
「这是哪一类过程项、处于生命周期哪一段」的分类。结果是:

- **前端无法统一渲染**:计划是消息文本、工具是审计卡片、todo 是清单、文件变更是
  diff——每类各自解析,新增一类就加一套组件;
- **plan 不是一等过程项**:计划只存在 `runs.plan_markdown` 快照 + 两条事件
  (`run.planned.v1` / `run.plan.edited.v1`),修订历史要靠快照回看,版本不可寻址;
- **无法按 item 回放/中断/续跑**:事件流能拼出正文,但拼不出「模型做过哪些过程项、
  各自从何时到何时、结果如何」。

Codex 的做法是把 plan / commandExecution / fileChange / mcpToolCall / webSearch
定义成自带 `started → delta → completed` 生命周期的 **item**;AG-UI 也有
Interrupts / State / Subagents / Reasoning 事件族。本设计把 item 分类学落到现有
事件溯源上(**零迁移**),先对齐 thread/turn/item 三级与 plan 一等 item,
AG-UI 适配层留到后续(见 §9)。

## 2. 三级模型

| 层         | 本系统对应                                                                 | 标识                                                                                        | 语义                                                     |
| ---------- | -------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- | -------------------------------------------------------- |
| **thread** | 会话(`ChatConversation`);无会话的 run 以 `run:<root_run_id>` 自成一 thread | `thread_id`                                                                                 | 同 thread 内多 turn 共享上下文与历史                     |
| **turn**   | run(用户的一次任务请求)                                                    | `turn_id = run.id`                                                                          | retry/resume 是同 thread 的新 turn(`attempt` 区分重跑)   |
| **item**   | run 内的原子过程项(计划/工具/文件变更/MCP 调用/检索/todo/子代理)           | `item_id = "<run_id>:<attempt>:<kind>:<n>"`;plan 用 `"<run_id>:plan:<version>"`(按版本寻址) | 只增不改,`started/completed` 两条按 `item_id` 合并成一项 |

`thread_id` 解析规则(同一份实现,`services/items.py`):

1. run 有 `conversation_id` → `thread_id = conversation_id`;
2. 否则沿 `parent_run_id` 链找到根 run → `thread_id = f"run:{root.id}"`
   (retry/子 run 与父 run 同 thread;链深上限 8 层,防环)。

`turn_id` 恒为 `run.id`(每次 run 都是独立 turn);`attempt` 记录 resume 重跑次数。

## 3. 事件契约 `run.item.v1`

一条 item 事件 = 一个过程项的某个生命周期节点。payload:

| 字段          | 类型            | 必填 | 说明                                                                                 |
| ------------- | --------------- | ---- | ------------------------------------------------------------------------------------ |
| `item_id`     | string          | 是   | 项标识;同项多相位共用同一 `item_id`                                                  |
| `thread_id`   | string          | 是   | 见 §2                                                                                |
| `turn_id`     | string          | 是   | `run.id`                                                                             |
| `kind`        | string          | 是   | `plan` / `tool` / `file_change` / `mcp_call` / `search` / `todo` / `subagent`(见 §4) |
| `phase`       | string          | 是   | `started` / `delta` / `completed` / `failed`(见 §5)                                  |
| `status`      | string          | 否   | 终态细粒度:`completed` / `failed` / `denied`;`started` 不带(投影视为 `running`)      |
| `node`        | string \| null  | 否   | 产出该事件的图节点(`plan`/`execute`/`tool_exec`);计划编辑、todo 快照为 `null`        |
| `step_id`     | string \| null  | 否   | 关联的 `run.step.v1` 步骤(07 S1);拿不到时为 `null`                                   |
| `attempt`     | integer         | 是   | run 的尝试次数                                                                       |
| `title`       | string          | 是   | 短标题,前端直接显示(如 `写入 src/a.ts`、`检索:fastapi`、`计划(第 2 版)`)             |
| `data`        | object          | 是   | kind 专属结构化内容(见 §4);无内容时为 `{}`                                           |
| `started_at`  | string(ISO8601) | 否   | 该相位开始时间(started 相位=项开始时间;completed 相位=项开始时间,便于时长计算)       |
| `finished_at` | string(ISO8601) | 否   | 完成时间,仅 completed/failed 相位带                                                  |
| `duration_ms` | integer         | 否   | 完成相位带,`finished_at - started_at` 的毫秒数                                       |

示例(工具项,两条事件):

```json
{
  "item_id": "run_abc:1:file_change:2",
  "thread_id": "conv_9f",
  "turn_id": "run_abc",
  "kind": "file_change",
  "phase": "started",
  "node": "execute",
  "step_id": "run_abc:1:execute:1",
  "attempt": 1,
  "title": "写入 src/a.ts",
  "data": { "name": "write", "arguments": "{\"path\":\"src/a.ts\"}" },
  "started_at": "2026-10-28T12:00:01.234567+00:00"
}
```

规则:

- **append-only**:item 事件写进 `run_events`(seq 单调),不改表、不加列(零迁移);
- **不进 outbox**:`record_outbox=False`,与 `token.delta.v1` / `run.step.v1` 同级,
  是展示/回放记录;对外领域事件仍由既有 `run.*.v1` 承担;
- **回放可见**:`GET /runs/{id}/events` 与 SSE **包含** `run.item.v1`(只排除
  `run.step.v1` 这类高噪声步骤事件),断线重放可重建完整过程;
- **同项合并**:同 `item_id` 的 `started` + `completed` 两相位由投影合并为一项
  (§6);`delta` 相位预留给「同项的增量输出」(命令流式输出等),当前计划正文
  仍走 `token.delta.v1`,item 在 `completed` 落全文。

## 4. kind 与 data

| kind          | 触发点                                                  | data 字段(关键)                                                                                                    | 说明                                                                    |
| ------------- | ------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------- |
| `plan`        | `run_execution._invoke_plan`(生成)/ `update_plan`(编辑) | `version`(第几版)、`supersedes`(被替代的 item_id)、`content`(计划全文)、`chars`                                    | **一等 item**:plan 修订=新版本,不再只有快照见 `runs.plan_markdown`      |
| `tool`        | `graph/nodes.py` execute/tool_exec 的每次工具执行       | `name`、`arguments`、`ok`、`detail`、`risk`、`decision`、`tool_call_id`、`error_code`、`result_chars`、`truncated` | 普通工具(读/列/搜索/执行等)                                             |
| `file_change` | 同上;工具名 `write`/`edit`                              | 同 `tool` + `paths`、`sha256_before`、`sha256_after`                                                               | 文件变更;前端可跳 diff                                                  |
| `mcp_call`    | 同上;工具名 `mcp__<slug>__<tool>`                       | `server`(slug)、`tool`、`name`、`arguments`、`ok`、`duration_ms`、`error_code`                                     | MCP 远程调用                                                            |
| `search`      | 同上;工具名 `fetch`/`search_knowledge`                  | `name`、`arguments`、`ok`、`duration_ms`                                                                           | 检索/抓取                                                               |
| `todo`        | `services/todos.py` 的 `todo_write` 写入快照时          | `todos`、`counts`、`revision`                                                                                      | 任务清单快照升级为一等 item(`run.todo.updated.v1` 仍保留)               |
| `subagent`    | `services/subagents.py` 的 `spawn_subagent`(P1-E)       | `child_run_id`、`agent_name`、`child_status`、`summary`、`usage`、`reason`(失败时)                                 | 子代理委派(契约见 [subagents.md](subagents.md));`started` 带工具面/超时 |

分类规则集中在 `graph/items.py::classify_tool_kind(name)`(纯函数,可单测):

1. `todo_write` → `todo`;
2. `mcp__*` → `mcp_call`;
3. `write` / `edit` → `file_change`;
4. `fetch` / `search_knowledge` → `search`;
5. 其余(`read`/`glob`/`grep`/`list_dir`/`exec`/`ask_question`…)→ `tool`。

## 5. 相位语义

| phase       | 何时落                                    | 说明                                     |
| ----------- | ----------------------------------------- | ---------------------------------------- |
| `started`   | 过程项开始(计划起草、工具执行前)          | 前端显示「进行中」;带开始时间与初始数据  |
| `delta`     | 过程项进行中产生增量(当前预留,暂无发射点) | 同 `item_id` 追加;避免每 token 一条 item |
| `completed` | 过程项结束                                | 带 `status` 与结果 data、结束时间、耗时  |
| `failed`    | 过程项失败(计划起草异常;工具执行抛错)     | 带 `status=failed`;run 级失败另有事件    |

`status` 细粒度(仅终态):

- `completed`:正常完成;
- `failed`:执行失败(工具错误信封或异常);
- `denied`:未执行(审批策略禁止/确认被拒/参数非法),item 只有一条 `completed`
  事件(`status=denied`),不伪造 `started`。

## 6. 投影 `GET /api/v1/runs/{id}/items`

前端不直接拼原始事件:服务端把 `run.item.v1` 投影成「每项一条」的视图
(`services/items.py::list_items`,与 `/steps` 同为事件投影,零迁移)。

`RunItemRead` 字段:`item_id`、`thread_id`、`turn_id`、`kind`、`phase`(最新相位)、
`status`(终态细粒度或 `running`)、`node`、`step_id`、`attempt`、`title`、`seq`
(首条事件的 seq,排序锚点)、`started_at`、`finished_at`、`duration_ms`、`data`
(各相位 data 按 key 浅合并,后写覆盖前写)。

合并规则:

- 按事件 seq 升序遍历,`item_id` 首次出现决定顺序与静态字段;
- 例外:`node`/`step_id` 允许由后续相位补全——plan 的 `started` 相位在计划步骤
  结束前落库、拿不到 `step_id`,不补全会让投影永远停在 `null`;
- `phase`/`status`/`finished_at`/`duration_ms` 取最新相位;
- `data` 按 key 浅合并(旧值先、新值后),`kind` 专属字段不删;
- 无 `run.item.v1` 的 run 返回空数组(不是 404)。

## 7. 发射点(实现锚点)

| 位置                                                   | 内容                                                                                                         |
| ------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------ |
| `graph/items.py`                                       | 分类学常量、`ItemSpan`、`ItemProjector`、`classify_tool_kind`(节点只上报,不落库)                             |
| `graph/steps.py`                                       | `StepSpan` 增加 `step_id`/`attempt`/`round`;`StepProjector` 在 `begin` 即分配 step_id,暴露当前步骤 id        |
| `services/run_events.py`                               | `_RunItemSink` + `_item_stream`:图调用边界把 item span 落成 `run.item.v1`(含 thread/turn/item id 与 step_id) |
| `services/run_execution.py`                            | `_invoke_plan` 落 plan `started`/`completed`(或 `failed`);`update_plan` 落新版本 `completed`                 |
| `graph/nodes.py`                                       | execute/tool_exec 每次工具调用落 `started` + `completed`(denied 只落 `completed`);节点经 `runtime.items`     |
| `services/todos.py`                                    | `todo_write` 落 `run.todo.updated.v1` 后追加 `kind=todo` 的 item                                             |
| `services/subagents.py`                                | `spawn_subagent` 落 `kind=subagent` 的 `started`/`completed`(或 `failed`)item(P1-E)                          |
| `graph/runtime.py` / `run_execution_approvals._config` | `GraphRuntime.items` 注入(与 delta/steps 同一机制)                                                           |

## 8. 前端渲染

- 统一 item 渲染器 `apps/web/src/components/console/run-item-timeline.tsx`:
  按 `kind` 选择卡片(计划=Markdown+版本徽标、工具=参数/结果折叠、文件变更=路径与
  hash、MCP=server/tool、检索=查询、todo=清单);
- 每项**可展开/折叠**:默认折叠结果详情,展开显示 `data` 结构化字段;`started`
  项显示进行中,`failed`/`denied` 显示状态徽标;
- 计划项显示版本徽标(第 N 版),历史版本折叠在「旧版本」分组里——满足「plan
  修改落新 item 版本」;
- 数据来自 `GET /runs/{id}/items`(轮询快照,与 `/steps` 同频);SSE 仍推
  `run.item.v1` 原始事件,`useRunEvents` 不感知 item 分类即可(未知事件忽略)。

## 9. 与既有模型的边界

- **step(S1)**:item 与 step 是「过程项」与「节点步骤」两个维度,item 通过
  `step_id` 挂到 step 上;`GET /runs/{id}/steps` 契约不变,步骤时间线继续存在。
- **S2(step 级 token/成本)**:item 的 `step_id` 就是 S2 的锚点;token 流仍是
  `token.delta.v1`,后续做成本归因时按 step_id 聚合即可,不需要新增 item 事件。
- **checkpoint(P1-C)**:item 的 `step_id` 为「过程项 ↔ checkpoint」提供定位锚点,
  checkpoint 回退时可按 item 区间呈现。
- **AG-UI(后续)**:`run.item.v1` 的 kind/phase 可直接映射到 AG-UI 的 activity
  事件族;Interrupts/State/Subagents 事件族不在本期(见 08a 矩阵第 7 条)。
- **fallback(P1-G)**:`run.llm.fallback.v1` 是**普通 run 事件**,不是过程项 item——
  没有 `item_id`/相位,`record_outbox=False` 但进 `GET /runs/{id}/events` 与 SSE 回放,
  前端按事件流渲染(未知类型不影响正文);契约见 [model-routing.md](model-routing.md)。
- **不做**:P1-D 本身不改表(子代理的 `parent_kind`/`agent_*` 列属 P1-E);不把
  `token.delta.v1` 改成 item(正文流保持独立);item 不进 outbox(展示面事件);
  子 run 的事件树已随 P1-E 落地(父级 `kind=subagent` + 子 run 事件流同
  thread/`turn_id=child_run_id`,见 [subagents.md](subagents.md))。

## 10. 验收对照

| 08-refresh P1-D 验收    | 本设计的落点                                                                   |
| ----------------------- | ------------------------------------------------------------------------------ |
| UI 能按 item 展开/折叠  | `run-item-timeline.tsx` 每项折叠结果、展开结构化 data;run 详情新增「运行项」   |
| plan 修改落新 item 版本 | `item_id="<run>:plan:<version>"` + `data.version/supersedes`;编辑产生新版本    |
| 事件可回放重建完整过程  | `run.item.v1` append-only、进 `/events` 与 SSE;`/items` 投影可还原每项生命周期 |

## 11. 会话读模型来源与轮询口径(2026-11-18)

会话工作台(`apps/web/src/features/chat/use-chat-queries.ts`)原先对同一个 run 同时开着
四个 1.5–2s 轮询(`/runs/{id}` 2s、`/plan`、`/steps`、`/todos` 各 1.5s),叠加 SSE 与侧栏 5s
列表,一个 run 运行中约 2.7 req/s。这一节记录收敛后的口径。

### 11.1 服务端:步骤可选进流

- `GET /v1/runs/{id}/events/stream?include_steps=1` 让 `run.step.v1` 也进 SSE
  (默认 `false`,审计视图与既有 4 个「step 不进事件回放」断言不变);
- `sse_poll_interval_seconds` 默认 0.5 → 1.0:前端已事件驱动,该值只决定事件到浏览器的延迟,
  0.5 等于每秒两次打库;
- `list_events` 的过滤逻辑未动:默认仍 `event.type != "run.step.v1"`。

### 11.2 前端:投影优先、断线回落

| 数据         | 连上(事件驱动)                                        | 未连上(回落)            |
| ------------ | ----------------------------------------------------- | ----------------------- |
| 步骤 `steps` | `stepsFrom(events)`(投影,含 `cancelled`)              | `GET /steps` 1.5s       |
| 清单 `todos` | `todosFrom(events)`(取最后一条全量 payload)           | `GET /todos` 1.5s       |
| 计划 `plan`  | 只在 `run.planned.v1`/`run.plan.edited.v1` 时失效重取 | 打开时取一次 + 事件失效 |
| run 状态     | `lastStatusEventSeq` 变化即失效重取(过滤噪声事件)     | `GET /runs/{id}` 2s     |

- 噪声事件(`run.step.v1`/`run.item.v1`/`run.tool.called.v1`/`run.tool.progress.v1`/
  `token.delta.v1`/usage、score、todo、context、compaction、fallback 等)不触发 run 失效,
  避免每帧都重拉;`run.tool.called.v1` 随每个工具完成即时落库,`run.tool.progress.v1`
  在模型生成工具参数/工具执行期间按时间节流落库(展示面,不进 outbox);
- SSE 正常收尾(`ended`)时统一刷新一次 run、消息列表与会话列表;
- **断线必须回落轮询**:`connected === false` 才启用读模型查询,否则断网后界面就是死的。

结果是运行中页面只剩侧栏列表 5s 常驻(约 0.2 req/s),SSE 1s 一次服务端查库。
侧栏这 5s 已由 §12 的账号级状态流取代(连上即停,未连上 30s 兜底),因此上面表格里的
「run 状态」在 `/runs` 看板与侧栏侧也一并事件化了。

### 11.3 残余

- 抽屉(`/runs` 详情,`use-run-detail.ts`)已由 §13 事件化(2026-11-18),不再 6 个轮询;
- `/steps`、`/todos` 端点仍是「读整份事件表再投影」,run 越长越贵;
- `subagents` 在 `awaiting_subagent` 时仍 1.5s 轮询(见 [subagents.md](subagents.md) §6)。

## 12. 账号级任务状态流(2026-11-18)

会话内单个 run 有 SSE(§11),但**账号级没有事件源**:侧栏状态点与 `/runs` 看板共用的
`['runs']` 列表只能 5s 轮询(`GET /api/v1/runs?limit=50`)。通知流也救不了:它只覆盖
`NOTIFY_STATUSES`(审批/确认/提问/终态),不含 `planning`/`running`,且收到帧只失效
`['notifications']`。这一节记录新增的账号级订阅。

### 12.1 服务端:`GET /api/v1/runs/stream`

- 帧:`id: <updated_at.isoformat()>|<run_id>`、`event: run.state.v1`、
  `data: {"cursor": "<同 id>", "run": <RunRead>}`;先发 `: ready`,空闲每
  `sse_keepalive_polls` 发 `: keep-alive`;
- 游标是 `(updated_at, id)` 复合键(同毫秒多行靠 id 定序),查询
  `RunRepository.list_changed_after(account_id, updated_at, run_id, limit=200)`;
  没有游标时从最近 60s 的变更开始,覆盖「拉列表 → 建流」之间漏掉的那段;
- 游标非法 → 建流之前 400 `sse.bad_cursor`(不是流里报错);
- **必须声明在 `/{run_id}` 之前**:FastAPI 按注册顺序匹配,否则 `/stream` 会被当成某个 run 的 id;
  `tests/test_runs_stream.py` 用 OpenAPI 的 paths 顺序钉住这一点(本版 FastAPI 把
  `include_router` 收成 `_IncludedRouter`,`app.routes` 上看不到扁平 path);
- 账号级长连接,**不发 `stream.end`**(客户端断开即结束)。

实现:`services/runs_stream.py`(`runs_stream`/`parse_runs_cursor`/`encode_runs_cursor`)、
`core/sse.py::cursor_event_frame`、`api/v1/runs.py::stream_runs`。

### 12.2 前端:推送写缓存,30s 兜底

| 数据                     | 连上(推送)                                                        | 未连上(回落)                   |
| ------------------------ | ----------------------------------------------------------------- | ------------------------------ |
| `['runs','page',q]` 分页 | `upsertRun` 按 id 合并进已缓存页;新 run 且命中该页 q 才前插第一页 | `GET /runs?limit&cursor&q` 30s |

- 帧里带整份摘要(与 `GET /runs/{id}` 同形),**直接落缓存**:若收到变化再拉列表,就等于把
  定时轮询换成事件触发的轮询,请求数不减;
- 列表/详情缓存**未加载时不凭空写入**(否则 `useQuery` 会以为数据已就绪、再也不拉全量);
- 2026-11-22:列表分页化——看板与侧栏共用 `useInfiniteQuery`(`['runs','page',q]`,`q` 为搜索词),
  服务端 keyset 游标 `(created_at,id)`、响应 `{items,next_cursor}`;推送帧先按 id 合并进所有已缓存页,
  只有新 run 且 title/goal 命中该页 `q` 才前插(见 `runs-stream.ts::applyRunState`);
- 断线指数退避 1s→30s 重连,带最后一帧的 `Last-Event-ID` 续传;连接状态经
  `useSyncExternalStore` 暴露(模块级单例),侧栏(`use-sidebar-model.ts`)与看板
  (`use-runs-model.ts`)据此把 `refetchInterval` 从 5000 改成 `connected ? false : 30_000`;
- 挂在 `ConsoleLayout`(与通知流同层):侧栏可隐藏,挂在侧栏里会随卸载断流。

结果:空闲期账号级零请求,运行中只剩 1s 的 SSE 查库与兜底外的按需失效。

### 12.3 残余

- 扫描式推送不是事件总线:状态变化到帧有 `sse_poll_interval_seconds`(1s)级延迟;
  `runs.updated_at` 无索引(账号内行数小时可接受,量级大后需补复合索引 + 迁移);
- 每个标签页一条账号级连接(后续可用 `BroadcastChannel` 复用);
- 通知流仍值得保留:它负责 toast 与通知中心失效,与状态流职责不同;
- 列表兜底 30s 仍在:半开连接(不报错但收不到帧)只能靠兜底纠正。

## 13. 详情抽屉读模型事件化(2026-11-18)

`/runs` 详情抽屉(`apps/web/src/features/runs/use-run-detail.ts`)原先对同一个 run 开着
6 个 1.5–2s 轮询:`GET /runs/{id}` 2s、`/steps`、`/items`、`/todos`、`/subagents`、`/usage`
各 1.5s。§11 把会话页收敛后,这里是前端最重的一处轮询。这一节记录收敛口径。

### 13.1 前提:抽屉要的读模型都已在事件流里

- `run.step.v1` 默认被 `list_events` 滤掉,开 `include_steps=1` 才进 SSE(§11.1);
- `run.item.v1`、`run.todo.updated.v1`、`run.usage.v1`、`run.subagent.waiting.v1`、
  `run.subagent.resumed.v1` **本来就在**流里,只是前端此前没从事件里取;
- `run.item.v1` 的服务端投影 `items.py::list_items` 是纯折叠:按 `item_id` 首次出现定序,
  静态字段取首帧,`phase`/`status`/`finished_at`/`duration_ms` 取最新,`data` 按 key 浅合并。
  纯函数、不查库 ⇒ 客户端可以同规则折叠,不必多拉 `/items`。

### 13.2 前端:投影优先、断线回落、事件失效

| 数据               | 连上(事件驱动)                                  | 未连上(回落,均 1.5s)           |
| ------------------ | ----------------------------------------------- | ------------------------------ |
| 步骤 `steps`       | `stepsFrom(events)`                             | `GET /steps`                   |
| 过程项 `items`     | `itemsFrom(events)`(与 `list_items` 同规则折叠) | `GET /items`                   |
| 清单 `todos`       | `todosFrom(events)`                             | `GET /todos`                   |
| run 状态           | `lastStatusEventSeq` 变化即失效(过滤噪声事件)   | `GET /runs/{id}` 2s            |
| 计划/指令          | `run.planned.v1`/`run.plan.edited.v1` 失效重取  | 打开时取一次                   |
| 用量 `usage`       | `lastUsageEventSeq` 变化即失效                  | 打开时取一次                   |
| 子代理 `subagents` | `subagent.waiting.v1`/`resumed.v1` 失效         | 仅 `awaiting_subagent` 时 1.5s |

- 投影函数在 `apps/web/src/lib/presentation/projections.ts`(`stepsFrom`/`todosFrom`/
  `itemsFrom`/`lastUsageEventSeq`/`lastSubagentEventSeq`),与服务端投影对拍
  (`apps/web/src/lib/presentation/projections.test.ts`);
- 回落查询 `enabled: !connected && !ended`,run 终态后连 1.5s 也不开;
- `ended` 时统一失效 run/计划/指令/步骤/过程项/清单/子代理/用量,补齐收尾那一帧。

结果是连上时抽屉对同一 run **零轮询**,只有全局 1s 的 SSE 查库;断线才回到 1.5s 兜底。

### 13.3 残余

- 客户端折叠规则必须与服务端 `items.py::list_items` 保持一致,改一处要同时改
  `apps/web/src/lib/presentation/projections.ts`(测试对拍只在字段层面,不覆盖新增字段);
- 断线兜底仍是「读整份事件表再投影」的端点(`/steps`、`/items`、`/todos`),run 越长越贵;
- 抽屉的 checkpoints/side-effects/artifacts 仍是按需拉取,未纳入事件驱动(变化频率低);
- 子代理清单在 `awaiting_subagent` 且断线时仍 1.5s 轮询(见 [subagents.md](subagents.md) §6)。
