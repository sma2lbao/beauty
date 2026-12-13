# 对话轮与任务执行内核

> 状态：已落地（2026-12-13）

## 1. 两个执行档

| 档位             | 容器                         | 生命周期                                 | 过程记录                           | 确认语义                     |
| ---------------- | ---------------------------- | ---------------------------------------- | ---------------------------------- | ---------------------------- |
| 直接对话（turn） | 请求内，不建 run             | 请求结束即结束；客户端断开保留已产出正文 | assistant 消息的 `tool_calls` 快照 | 写操作就地确认（pending 表） |
| 任务（run）      | `runs` 行 + job / checkpoint | 可暂停、恢复、取消、重试                 | `run_events` / `run.item.v1`       | 图内确认闸（interrupt）      |

分档由 `triage` 决定，显式 `mode` 可覆盖。两档共享同一个工具执行内核，但不共享状态机。

## 2. 工具执行内核

一次调用的顺序固定为：

1. PreToolUse hook（deny 短路，不进入策略求值）；
2. 审批策略（`auto | confirm | deny`，参数级规则可显式 auto）；
3. 风险档位与确认模式 → 执行计划；
4. 执行（可包取消/超时 guard）；
5. 大结果 offload；
6. 审计记录；
7. PostToolUse hook（note 只进模型可见正文，不进审计/过程项）。

确认模式：

- `gate`：任务图——写/危险都进确认闸，auto 一律 approved；
- `inline`：对话——写操作出就地确认卡，危险操作拒绝并引导改用任务；
- `none`：对话但没有确认通道——写操作如实拒绝。

不变量：

- hook deny 不产生确认卡，也不再求值审批策略；
- PostToolUse 只在真正执行后运行，且晚于审计记录与过程项收口；
- 审计记录的 `decision` 是 `auto | approved | denied | hook_denied`；对话里被拒绝的
  危险操作沿用旧 tool 帧契约标 `confirm`（`ok=false`），不伪装成 denied；
- 写操作的 `approved` 下限：任务图 auto 与人工确认都为 true；对话只对显式
  auto 的写操作为 true，只读为 false。

## 3. 对话过程项快照

`chat_messages.tool_calls` 是 JSON 数组，元素与 `run.tool.called.v1` 的展示字段同形：
`name / arguments / ok / detail / risk / decision / error_code / duration_ms /
result_chars / truncated`；写操作确认还可能带 `confirmation_id / expires_at`。

边界：

- `detail` 截到 200 字符；完整结果仍以 tool-service 审计（`tool_calls`）为准；
- 只有本轮产出正文时才随 assistant 消息落库；中断且无正文的轮次不落消息（与旧行为一致）；
- 旧消息缺省为空数组，前端按"没有过程项"渲染。

## 4. 残余

- 对话轮仍不可服务端取消：客户端断开只保证已产出正文落库；
- 对话轮的过程项是"本轮结束时的快照"，不是逐 item 的可续传事件；断线重连只能看到已落库的消息；
- `tool_calls` 随消息行增长，单轮工具很多时消息体积上升；需要时再拆子表；
- 任务图与对话仍是两套状态机；统一为单状态机的前置条件见
  [ADR-013](../decisions/013-chat-run-kernel.md)。
