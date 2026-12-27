# 工具执行面设计:exec / web_search / todo(P1-L)

> 状态:**exec MVP(2026-10-27)、todo 第一轮(2026-10-27)、web_search(2026-11-10,M3)与后台任务 job_start/job_output/job_kill(2026-11-10,M2)已落地**;M2 后半的跨实例持久 shell 已于 2026-11-15 落地(契约 [persistent-shell.md](persistent-shell.md))。范围:exec 在 `services/tool-service`(契约/执行/审批/审计),orchestrator 侧不加新代码(危险工具复用既有审批链);todo 在 `services/agent-orchestrator`(进程内工具 + run 快照 + 事件 + 提示注入 + 只读 API,不进 tool-service 目录)。2026-11-04 补 §7.6「对话内写操作就地确认」(连接器/MCP 写工具),既有 exec 审批链不变。
> 关联:需求来自 P1-L(工具面「执行/发现」);`docs/contracts/tool-service.md`(D13 修订注记);`docs/contracts/context-engineering.md`(大工具结果 offload);双工具分工与 `run_code` 见 [code-execution.md](code-execution.md)。

## 1. 摘要

云端 run 此前只能读/写/改文件,**不能执行命令**:「改完跑测试」的闭环缺失(桌面本地模式已有 `run_command`,云端没有等价能力)。本册把「跨主流 agent 的必需执行面」拆成三件,并只落第一件:

- **exec(已落地)**:`tool-service` 目录新增一等工具,在**工作区沙箱内**执行一条 shell 命令。风险档 `destructive`(legacy `danger`),默认关闭,开启后必须人工确认;输出自带截断与回读提示。
- **web_search(已落地,2026-11-10)**:公网检索,服务端出站调用 tavily/brave,返回 rank/title/url/snippet 供模型引用;出口校验复用 `fetch` 的公网地址判定,默认关闭(`TOOL__SEARCH_ENABLED`);契约见 [web-search.md](web-search.md)。
- **todo(已落地,第一轮)**:`todo_write` 是 **orchestrator 进程内**的 run 级工具(不进 tool-service 目录):模型把任务清单整包覆盖写进 `runs.todos` 快照、落 `run.todo.updated.v1` 事件,并在每轮 execute/verify/deliver 的系统提示里注入极简清单;只读端点 `GET /api/v1/runs/{id}/todos`,前端在 run 详情与会话右栏显示「任务清单」。item 化已随 P1-D 落地(2026-10-28):`todo_write` 写快照时追加 `kind=todo` 的 `run.item.v1`,`run.todo.updated.v1` 保留(见 §13.3)。

五条关键决策:

1. **exec 是目录一等公民**,不是 orchestrator 的私有能力:执行、限额、审计、幂等、账号隔离继续由 `tool-service` 统一承担,orchestrator 无需改代码。
2. **默认关闭(`TOOL__EXEC_ENABLED=false`)**:`destructive` 工具一旦出现在启用目录里,orchestrator 的 plan 闸会对**所有** run 触发人工确认(`_has_dangerous_tools`)。默认关闭保证既有部署行为零变化。
3. **执行协议与文件工具分家**:`read`/`write` 等走沙箱内 helper 脚本(stdin 传 JSON 请求、返回 JSON 信封、路径 jail 在 helper 内);`exec` 需要真实 argv、cwd 与退出码,直接调 `SandboxProvider.exec`,不经 helper。
4. **结果不撞 25K 上限**:exec 自行截断 stdout(16,000 字符)/stderr(8,000 字符),再按整包 JSON 体积回缩到 `MAX_TOOL_CHARS`(25,000)以内,并提示「重定向到文件后用 read 读」。
5. **复核 D13**:`tool-service` 设计稿原决定「不引入任意命令执行、不开沙箱联网」;现在沙箱(microVM + `network=deny`)提供了执行边界,缺的是**受控暴露**。本册修订 D13 的适用范围:文件 helper 仍然不执行命令,exec 是独立受控通道(默认关 + 确认 + 审计)。

## 2. 现状(证据)

| 能力         | 落地前                                                                                                                       | 位置                                                                                                  |
| ------------ | ---------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| 文件工具     | 已有:`read`/`glob`/`grep`/`list_dir`/`write`/`edit`,全部在沙箱内、路径 jail 在 helper                                        | `services/tool-service/tool_service/services/catalog/remote_tools.py`                                 |
| 命令执行     | 缺失:目录 9 个工具里没有 exec,也没有 shell                                                                                   | 同上 `TOOLS`                                                                                          |
| 内部 exec    | 有,但只服务内部逻辑:上下文文件发现、技能执行                                                                                 | `services/agent-orchestrator/agent_orchestrator/context/sandbox_files.py`、`services/skill_runner.py` |
| 桌面本地模式 | 有 `run_command`(工作区根目录、默认 120s、>256KB 截断)                                                                       | `apps/desktop/src/main/local/agent.ts`                                                                |
| 沙箱隔离     | 内核级隔离默认(microsandbox microVM;可选 e2b、sandboxd gVisor + Docker),`sandbox_network=deny`,exec 默认 60s、256KB 输出上限 | `services/workspace-service/workspace_service/services/sandbox_provider/`                             |
| 结果上限     | 超过 25,000 字符直接回 `tool.too_large`(模型拿不到更大结果)                                                                  | `services/tool-service/tool_service/constants.py`                                                     |

D13 原文(需修订的决策)在 `docs/contracts/tool-service.md` §1.1 决策表:「不引入任意命令执行、不开沙箱联网」。当时的理由是没有可用的隔离执行面;**当前沙箱已经具备**(microVM + 网络 deny + 输出/超时上限),因此改为「默认关闭、按部署开启、逐次确认」。

## 3. 目标与非目标

### 3.1 目标

1. 开启后,一个 run 能完成「改文件 → 跑测试/构建 → 读失败原因 → 再改」闭环,不再依赖人肉在本地跑命令。
2. 输出可控可读:超长输出不会报错也不会撑爆上下文,有明确的回读路径(重定向到文件 + `read`)。
3. 危险边界可控:默认不暴露、逐次确认、沙箱隔离、`tool_calls` 可审计。
4. 关闭时行为与改造前完全一致(目录、执行、审批链路都不变)。

### 3.2 非目标

- 不开沙箱网络(`network=deny` 不变):`pip install` / `npm install` 之类需要 egress 的命令会失败,这是有意的边界。
- 不做持久 shell 会话 / PTY(二期,见 §11);后台任务已作为独立工具落地(`job_*`,见 [background-jobs.md](background-jobs.md))。
- 只读 shell 命令（如 `pwd`/`ls`/`git status`/`git remote -v`/`git ls-remote`/
  `git fetch`）在任务图里按 `read` 自动放行，不占用人工确认额度；任何重定向、
  命令替换、写文件参数或未知子命令仍按 `destructive` 走确认闸。
- 确认额度 `MAX_CONFIRM_CYCLES` 由 `AGENT_ORCHESTRATOR__MAX_CONFIRM_CYCLES`
  配置（默认 3）；耗尽后不再进入返工重试，直接失败并提示重新授权或新建任务。
- 不在宿主机执行任何命令;`LocalSandboxProvider`(无隔离)只允许本地单账号开发。
- 不替换文件工具:读文件优先 `read`(有 sha/行号/读前置),exec 只用于「必须有进程」的场景。

## 4. 与主流对照

| 方案        | 执行工具形态                                   | 审批/隔离             | 我们的取舍                                  |
| ----------- | ---------------------------------------------- | --------------------- | ------------------------------------------- |
| Claude Code | `Bash`(持久 shell 会话)+ sandbox 模式          | 权限规则 + 每命令确认 | 一期一次性 `sh -lc`,无持久会话              |
| Codex CLI   | `exec_command` + `write_stdin` + `apply_patch` | 沙箱模式 × 审批策略   | 对齐一次性执行;`apply_patch` 用 `edit` 替代 |
| Gemini CLI  | `run_shell_command`                            | 确认 + 超时           | 对齐(确认 + 超时)                           |
| Cursor      | `run_terminal_cmd`                             | 持久终端、用户可见    | 二期再考虑持久会话                          |
| OpenHands   | `BashTool`(tmux 持久会话)                      | 容器隔离              | 二期                                        |
| Deep Agents | `execute`(`sh -lc`)                            | 沙箱后端              | **对齐**(同形态)                            |
| AgentScope  | `execute_shell_command`                        | 容器/本地             | 对齐                                        |
| DSH         | `bash` + `job_start`/`job_output`/`job_kill`   | 沙箱 + 审批           | 一期只做 `bash` 等价物,后台任务二期         |

结论:主流都把**一次性命令执行**当作最小执行面,持久会话与后台任务是增速项而非必需项。我们在「确认 + 沙箱 + 截断」上对齐,在「持久会话」上明确延后。

## 5. exec 契约

| 字段            | 值                             |
| --------------- | ------------------------------ |
| name            | `exec`                         |
| risk            | `destructive`(legacy `danger`) |
| kind / executor | `function` / `sandbox`         |
| timeout_seconds | 60(descriptor 默认上限)        |

参数:

| 参数              | 类型    | 约束              | 说明                                                                                     |
| ----------------- | ------- | ----------------- | ---------------------------------------------------------------------------------------- |
| `command`         | string  | 必填,1..4000 字符 | 交给 `/bin/sh -lc` 的完整命令;可含管道/重定向/`&&`                                       |
| `cwd`             | string  | 可选,≤512 字符    | 相对 `/workspace` 的工作目录,默认 `/workspace`;绝对路径也接受,但必须落在 `/workspace` 内 |
| `timeout_seconds` | integer | 可选,1..120       | 本次命令超时(秒);省略时用 descriptor 默认 60,显式给出时按 1..120 夹取后生效              |

### 5.1 成功信封

命令跑完即 `ok=true`,**非零退出码不是执行失败**(失败信息在 stderr,模型需要它才能修):

| 字段                | 说明                                                              |
| ------------------- | ----------------------------------------------------------------- |
| `exit_code`         | 进程退出码;`124` 表示被超时终止,`126/127` 表示不可执行/找不到命令 |
| `stdout` / `stderr` | 文本输出(已截断)                                                  |
| `truncated`         | 任一输出被截断                                                    |
| `duration_ms`       | 沙箱侧执行耗时                                                    |
| `cwd`               | 实际生效的绝对工作目录                                            |
| `notes`             | 截断/回读提示(如「重定向到文件后用 read 读取」)                   |

### 5.2 失败信封

| code                         | 场景                                                            | retryable |
| ---------------------------- | --------------------------------------------------------------- | --------- |
| `tool.invalid_args`          | 参数不合法、`cwd` 逃出 `/workspace`                             | false     |
| `tool.timeout`               | 沙箱获取/命令执行超时(下游 `sandbox.exec_timeout` 也映射到这里) | true      |
| `tool.upstream_error`        | 沙箱不可用/连接失败/下游 5xx                                    | true      |
| `tool.not_found`             | exec 未开启(API 404,能力即权限边界)                             | false     |
| `tool.confirmation_required` | 未带 `approved=true`(API 403)                                   | false     |
| `tool.budget_exceeded`       | 单 run 工具调用次数超限                                         | false     |

### 5.3 截断与体积

- stdout 超过 **16,000** 字符 → 截断并置 `truncated=true`,附回读提示。
- stderr 超过 **8,000** 字符 → 同上(错误栈前段通常足够定位)。
- 截断后再按整包 JSON 体积回缩:必须 ≤ `MAX_TOOL_CHARS`(25,000),否则等比缩短两路输出并补 note。**exec 不会回 `tool.too_large`**。
- 输出是纯文本,不做 base64/图片;二进制产物应在沙箱内落盘,再用 `read`(文本)或交付物通道取回。

## 6. 执行路径

```text
orchestrator 工具调用
  → POST /v1/tools/exec:execute
      → 目录查找 + is_available(TOOL__EXEC_ENABLED)
      → 幂等重放检查(tool_call_id)
      → destructive 且未 approved → 403 tool.confirmation_required
      → 单 run 调用次数配额
      → ToolRunner.execute → _run_exec
          → 参数校验 → cwd 夹取 → sandbox.ensure → sandbox.exec(/bin/sh -lc command, cwd)
          → 截断/回缩 → 成功信封 → touch(TTL 续期)
      → tool_calls 审计落库
```

`_run_exec` 的关键点:

1. **不进 helper**:`helpers/fs_helper.py` 的协议是「stdin 传 JSON 请求 + 返回 JSON 信封 + 路径 jail」,塞进命令执行会多一层且拿不到真实退出码/信号;exec 直接调用 `SandboxProvider.exec`。
2. **argv 固定 `[/bin/sh, -lc, command]`**:与主流 `sh -lc` 语义一致(登录 shell 的简化版),支持管道与重定向;命令字符串长度由 schema 限制。
3. **cwd 夹取**:相对路径按 `/workspace` 解析,`posixpath.normpath` 归一后必须以 `/workspace` 开头,否则回 `tool.invalid_args`。注意这**不是**安全边界(shell 内仍可 `cd /et`),真正的边界是沙箱。
4. **超时**:请求带 `timeout_seconds` 时按 1..120 夹取后直接使用;不带时回退 `_timeout_seconds()`(descriptor 的 60s 优先,ExecutionContext 带超时时再取小);沙箱侧另有 `sandbox_exec_timeout_seconds`(默认 60)兜底。
5. **TTL 续期**:与文件工具一致,执行后 `touch`,失败不影响结果。

## 7. 审批与安全

### 7.1 风险档为什么是 destructive

shell 能绕过文件工具的路径 jail(直接 `cat /workspace/../etc/passwd` 之类,虽然沙箱内仍有边界)、能读进程环境、能起长期进程、能写任意沙箱内文件、能在沙箱内发起网络请求(策略上 deny)。风险等价于**任意代码执行**,而不是普通写入,因此按 `destructive`(legacy `danger`)对待。

### 7.2 审批链

1. **orchestrator plan 闸**:启用目录里存在危险工具时,`approval_gate_node` 一定 `interrupt`(kind=plan),人工确认后才执行计划。
2. **confirm 闸**:`RiskDefaultApproval` 对 `danger` 返回 CONFIRM → `interrupt`(kind=confirmation),批量 `writes_approved` 后以 `approved=true` 执行。
3. **tool-service 兜底**:`execute` 与 `ToolRunner` 都做「WRITE/DESTRUCTIVE 无 approved → 403」,防越权直连。
4. **目录开关**:`TOOL__EXEC_ENABLED=false` 时 list/get/execute 一致地视为不存在(404),不会有「目录没有但能执行」的缝。
5. **对话路径的就地确认(2026-11-04)**:`risk=write` 的工具(连接器 provider 写工具,或信任级别允许的 MCP 写工具,如 Notion MCP 的创建/更新类工具)在 chat 里不直接执行——orchestrator 落 pending 确认、前端卡片确认后以 `approved=true` 重放;tool-service 的「WRITE/DESTRUCTIVE 无 approved → 403」闸门不变(见 §7.6)。

### 7.3 打开 exec 的部署前提

- 沙箱必须用内核级隔离的 provider(`microsandbox` / `e2b` / `sandboxd`);`local` provider 无隔离,只允许本地单账号开发。
- `sandbox_network=deny` 保持默认;**不要**为了 `pip install` 打开网络。
- 单 run 配额(`TOOL__MAX_TOOL_CALLS_PER_RUN`)与沙箱 TTL 是唯一的时间/次数兜底,生产建议调低。
- 需要人工确认 UI(orchestrator 的 confirmation 闸);无人值守的自动化 run 不应开启 exec。

### 7.4 已知风险与缓解

| 风险                        | 缓解                                                                              |
| --------------------------- | --------------------------------------------------------------------------------- |
| 资源耗尽(CPU/内存/长跑进程) | 沙箱 cpus/memory 上限 + exec 超时 + microVM/gVisor 硬隔离(二期加 run 级 CPU 预算) |
| 沙箱内删掉交付物/改坏仓库   | 确认闸 + `git` 可回滚(工作区是账号文件真源,不在容器外)                            |
| 输出洪水                    | 16K/8K 截断 + 25K 硬上限 + note 提示回读                                          |
| 沙箱内 exfil(网络)          | `network=deny`;不开放 egress,`fetch` 与 exec 互不替代                             |
| 供应链(沙箱内装依赖)        | 默认失败;需要预装依赖应在镜像/工作区准备阶段完成                                  |
| microVM / gVisor 逃逸       | 依赖 microsandbox / E2B / gVisor 上游;紧跟安全公告,不以 exec 为信任边界           |
| 命令注入                    | 命令本身就是模型给的字符串,不经拼接;审批与沙箱是唯一防线                          |

### 7.5 与 P1-A 的关系

P1-A policy 引擎落地后,exec 可以按「命令前缀 allowlist」(如 `pytest`/`ruff`/`npm test`)自动放行,其余仍需确认;本册先保留全量确认,不做静态规则。

### 7.6 对话内写操作就地确认(2026-11-04)

`exec` 这类 `destructive` 工具仍只在任务图里走审批;MCP 写工具(`risk=write`,如 Notion MCP 的创建/更新类工具,工具名以 server `tools/list` 为准)在**对话**里同样需要人工确认,但不建 run,改用「就地确认」:

1. **对话可见工具**:orchestrator 裁剪为 `kind=function && risk!=danger`——READ/WRITE 都可见,DANGER(含 `exec`)不进对话,回喂提示改用「任务」。
2. **发起即挂起**:模型发起 `risk=write` 调用时**不执行**,落 `chat_tool_confirmations`(`status=pending`,TTL 10 分钟);SSE `tool` 帧带 `decision="confirm"`、`error_code="tool.confirmation_required"`、`ok=false`、`confirmation_id`、`expires_at`(ISO8601),并把「需要用户确认,不要重复调用」回喂模型。
3. **确认/取消**:`POST /v1/conversations/{cid}/tool-confirmations/{confirmation_id}/confirm` 以 `approved=true` 重放同一 `tool_call`(arguments 原样),结果落 assistant 消息并回填卡片;`.../cancel` 只改状态、不执行。
4. **幂等与错误码**:确认时对确认行加 `FOR UPDATE` 并校验状态,重复确认不重复执行;不存在/跨账号 404 `tool_confirmation.not_found`、过期 409 `tool_confirmation.expired`、已确认/已取消 409 `tool_confirmation.not_pending`、确认时工具已不可用 409 `tool_confirmation.tool_unavailable`。
5. **边界不变**:对话确认只是「取得 approved 的一条通道」,不替代 tool-service 的写闸门(§7.2 第 3 条)与任务图的审批链;确认时用与发消息相同一套工具箱装配(允许 write、排除 danger),不会出现「看到的工具」与「确认时执行的工具」漂移;前端确认卡片按会话粘性列表展示,SSE 重连不重复出卡。

**MCP 工具的风险从哪来**:orchestrator 按工具 `annotations` 与内置预设的只读前缀分档(详见 [connector.md](connector.md) §7)——`annotations.destructiveHint=true` → DANGER;`annotations.readOnlyHint=true` 或命中预设只读前缀 → READ;账号开「免确认执行」→ WRITE(对话内出确认卡);其余 → DANGER(不进对话)。

## 8. 审计与事件

- **审计行**:`tool_calls` 记录 `tool_name=exec`、`risk=destructive`、`decision=approved`、`arguments`(命令行,截 2000 字符)、`duration_ms`、`result_chars`、`sandbox_id`、`ok/error_code`、`truncated`。`exit_code` 在结果里,不新增数据库列(不改迁移)。
- **事件**:`run.tool.called.v1` 由 orchestrator 从审计行生成,`_tool_event_payload` 白名单会带 arguments/output 截断;offload 字段沿用 P1-F。**每个工具完成即落库并提交**(不再等图调用返回),图边界按已落库条数补写去重——否则一个 30s 的 `execute` 节点会让前端先空档、再一次性冒出全部工具卡。进行中的进度另发 `run.tool.progress.v1`(`{name, phase: generating|running, chars?, tool_call_id?}`,展示面事件、不进 outbox、按时间节流),前端据此显示「正在生成工具参数 / 正在执行」。`RUN_TOOL_EVENTS_STREAMING=false` 可退回旧的边界批量行为。
- **可观测**:前端 `/runs` 详情抽屉已有工具调用列表,命令行直接在 arguments 里可见,不需要新 UI。

## 9. 配置

| 变量                             | 默认    | 说明                                   |
| -------------------------------- | ------- | -------------------------------------- |
| `TOOL__EXEC_ENABLED`             | `false` | 开启 `exec`;关闭时目录不暴露、执行 404 |
| descriptor `timeout_seconds`     | `60`    | 单条命令默认上限(请求可降到 1..120)    |
| `TOOL__TOOL_TIMEOUT_SECONDS`     | `30`    | 全局默认(exec descriptor 覆盖为 60)    |
| `TOOL__MAX_TOOL_CALLS_PER_RUN`   | `60`    | 单 run 工具调用次数上限(含 exec)       |
| `TOOL__SANDBOX_TOOL_TTL_SECONDS` | `1800`  | 沙箱滑动 TTL                           |

orchestrator 侧无新配置:危险工具经目录自动进入审批链。

## 10. 测试计划

| 用例组     | 断言                                                                                    |
| ---------- | --------------------------------------------------------------------------------------- |
| 目录与开关 | 默认:list 不含 exec、GET 404、execute 404;开启:出现且 risk/executor 正确                |
| 执行成功   | argv 为 `[/bin/sh, -lc, command]`、cwd 默认 `/workspace`、`stdin` 为 None、信封字段齐全 |
| 非零退出   | `ok=true`、`exit_code` 原样、stderr 可读                                                |
| 截断       | stdout 20K → 16K、`truncated=true`、notes 有回读提示                                    |
| 体积回缩   | 极端换行输出下整包 JSON ≤ 25,000                                                        |
| cwd 夹取   | 相对路径归一、`..` 逃逸与 `/etc` 拒绝、`/workspace` 前缀比较不误伤 `/workspace2`        |
| 超时       | 请求 `timeout_seconds` 生效;下游 `sandbox.exec_timeout` → `tool.timeout`                |
| 上游故障   | `tool.upstream_error`、retryable=true                                                   |
| 审批       | 无 `approved` → 403 且不触达沙箱                                                        |
| 审计       | `tool_calls` 行 decision=approved、arguments 含命令行                                   |
| 零网络     | 全部打桩 `FakeSandboxProvider`,不发真实请求                                             |

## 11. 分期与验收

| 期  | 内容                                                           | 状态                                                                                                                         |
| --- | -------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| M1  | exec MVP:目录/开关/执行/审批/截断/审计/测试                    | **已落地(2026-10-27)**                                                                                                       |
| M2  | 后台任务(`job_start`/`job_output`/`job_kill`)+ 持久 shell 会话 | 后台任务**已落地(2026-11-10)**;持久 shell 待启动(可复用 workspace 的 PTY 会话);契约 [background-jobs.md](background-jobs.md) |
| M3  | `web_search`:搜索提供方 + 引用协议 + 出口策略                  | **已落地(2026-11-10)**;见 [web-search.md](web-search.md)                                                                     |
| M4  | `todo`:run 级任务清单(第一轮)                                  | **已落地(2026-10-27)**;item 化已随 P1-D 落地(2026-10-28)                                                                     |

M1 验收:

1. 开启 exec 的 run 能完成「改文件 → 跑测试 → 读失败 → 再改」闭环,命令与输出在 `/runs` 可见。
2. 关闭 exec 时,目录、执行、审批链路与改造前完全一致。
3. `tool-service` 全量测试通过,覆盖率不降(门禁 82)。
