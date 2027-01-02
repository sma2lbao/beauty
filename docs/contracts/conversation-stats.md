# 会话统计（对话面板指标）

> 状态：已落地（2027-01-02）。范围：agent-orchestrator 的对话轮统计、SSE `stats` 帧、`chat_message_stats` 持久化与会话聚合接口；前端会话统计面板、消息统计行与输入区上下文仪表。

## 1. 指标口径

- **TTFT（轮级 `ttft_ms`）**：orchestrator 收到本轮请求（`stream_message` / `stream_rewrite` 入口）→ 首个模型输出增量（`delta` 或 `reasoning` 原文）到达的墙钟毫秒。`thinking` 状态帧与 `tool_progress` 不算 token。无 token 输出时为 `null`。
- **`first_text_ms`**：请求入口 → 首个正文 `delta` 的墙钟毫秒。
- **单次调用计时**：`ttft_ms`（调用发起 → 首个 token）、`latency_ms`（调用发起 → 调用结束）、`generation_ms`（首个 token → 末个 token）。非流式调用只有 `latency_ms`，`ttft_ms` / `generation_ms` 为空。
- **TPS（`tps`）**：加权值 `Σ generated_tokens / Σ generation_ms * 1000`；`generated_tokens` 是有效解码子集（流式、`generation_ms > 0`、`completion_tokens >= 0`）的输出 token 之和，与分母同口径。会话级聚合累加每轮的 `generated_tokens`，不使用 `tokens.completion`（后者含非流式/无效计时调用）。分母不含首 token 等待与工具执行时间；无有效调用对时为 `null`，不伪造。
- **Token 用量**：`prompt` / `completion` / `total` / `cache_read` / `cache_write` / `uncached_input`（`max(0, prompt - cache_read - cache_write)`）/ `cache_hit_rate`（`cache_read / prompt`，prompt 为 0 时 `null`）/ `cost_usd`（全部未计价时 `null`）。缓存字段由网关 `UsageOut` 透传；`UsageSample` 与 `usage.report.v1` payload 均携带 `cache_read_tokens` / `cache_write_tokens`。
- **上下文基线**：`context.used_tokens = 最近一次正式调用 prompt_tokens + completion_tokens`；`context.window_tokens` 来自模型目录的 `context_window`（`/v1/models` 经 litellm `max_input_tokens` 解析，未知为 `null`）；`ratio = used / window`（窗口未知为 `null`，前端展示时 clamp 到 0–100%）。
- **上下文分项**：`system_prompt` / `tool_definitions` / `conversation_messages` / `other` 由 `services/context_usage.py` 估算，并按权威 `prompt_tokens` 归一（四项之和等于 `prompt_tokens`）；`estimated=true`，前端以 `~` 标记。
- **轮 / 步**：会话聚合 `turns` = 有 assistant 消息的已完成轮次；`steps` = 各轮 `tool_calls`（工具调用次数）之和；模型调用次数在单轮 `calls` 中单独记录。
- **模型用时 / 工具用时**：`model_ms = Σ latency_ms`（调用发起 → 结束，含首 token 等待）；`tool_ms = Σ 工具 duration_ms`（不含写操作确认等待）。
- **统计范围**：与 `usage_events` 一致，只统计正式回复的模型调用；triage、压缩摘要、记忆抽取等辅助调用不计入。

## 2. 采集与持久化

- `GatewayClient.stream_events` / `complete` 在每次调用结束时构造带缓存与计时字段的 `UsageSample`，记入当前 `UsageCollector`（contextvar）。
- 流式轮在 `_stream_turn` 的 `finally` 中聚合 `build_turn_stats`，与 assistant 回复同一短事务写入 `chat_message_stats`；无正文但有用量（失败/取消）时也写一行，`assistant_message_id` 为空。
- 非流式 `post_message` 的 chat 分支同样写入统计（无 TTFT/TPS）。
- `chat_message_stats` 以 `(account_id, user_message_id)` 唯一：编辑重发/重新生成复用同一 user 消息时原地更新；被丢弃消息的旧统计在重写首段事务里显式删除。
- 任务（run）路径不写本表；run 用量仍由 `run.usage.v1` 与 `GET /runs/{id}/usage` 承载。

## 3. SSE 契约

- 对话流与 rewrite 流在终态帧之前新增 `stats` 帧：`... → delta/tool → stats → done`；流内失败时 `... → stats → error`。
- 仅当本轮至少产生一个用量样本时发送；`run` 路径不发。`done` / `meta` 形状不变，旧客户端忽略未知帧即可。
- `stats` 载荷：`model`、`calls`、`tool_calls`、`ttft_ms`、`first_text_ms`、`model_ms`、`tool_ms`、`generation_ms`、`generated_tokens`、`tps`、`tokens{...}`、`context{used_tokens, window_tokens, ratio, breakdown}`、`by_model[]`。

## 4. 消息回放与会话聚合

- `GET /api/v1/conversations/{id}/messages` 的 assistant 消息可带 `stats`（旧消息为 `null`），来自 `chat_message_stats`。
- `GET /api/v1/conversations/{id}/stats` 返回 `turns`、`steps`、`model_ms`、`tool_ms`、`avg_ttft_ms`（有值轮次算术平均）、`tps`（加权）、`tokens`、`by_model`、`context`（最新一轮的上下文快照）；无统计的旧会话返回零值/空列表，不 404；账号隔离沿用会话归属校验。
- 前端在服务端聚合接口失败/未就绪时用消息上的 `stats` 按同一口径回退聚合。

## 5. 残余

- 上下文分项为估算值（CJK≈1 token、其余≈4 字符/token），只保证与权威 `prompt_tokens` 归一后总量一致，不保证逐项精确。
- 上下文窗口依赖 litellm 元数据；未知/BYOK 自定义模型为 `null`，前端不显示百分比。
- 任务（run）路径目前不写 `chat_message_stats`，会话统计只覆盖 chat 直答轮次；run 用量在 `/runs/{id}/usage` 查看。
- 辅助模型调用（triage、压缩摘要、记忆抽取）不计入会话统计，与现有 `usage_events` 口径一致。
- `ttft_ms` 包含分流、上下文装配、持久化与排队时间，是用户感知口径；单次调用级 TTFT 由样本的 `ttft_ms` 承载。
- 非流式 `post_message` 的 stats 里 `context.breakdown` 与 `context.window_tokens` 为 `null`（不跨服务查窗口，避免在请求事务内发起网络 IO；前端用模型目录 `context_window` 补百分比），TTFT/TPS 同样为 `null`。
- 默认思考档位（`reasoning_display=status` / `off`）只下发思考状态帧；思考期间前端显示「思考中」，不展示实时 TTFT；服务端 `ttft_ms` 仍以首个真实 token 增量（reasoning 原文或正文）为准，完成后以其为准。
