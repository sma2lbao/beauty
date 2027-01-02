/**
 * 会话统计相关 DTO(SSE stats 帧 / 消息回放 stats / 会话聚合接口)。
 * 由 conversations-api 重导出,保持调用方从同一处取类型。
 */

/** 一轮/会话的 token 用量(缓存字段已包含在 prompt 内)。 */
export type TurnTokens = {
  prompt: number;
  completion: number;
  total: number;
  cache_read: number;
  cache_write: number;
  uncached_input: number;
  cache_hit_rate: number | null;
  cost_usd: number | null;
};

/** 上下文分项(估算值,已按 prompt_tokens 归一)。 */
export type TurnContextBreakdown = {
  system_prompt: number;
  tool_definitions: number;
  conversation_messages: number;
  other: number;
  estimated: boolean;
};

/** 本轮结束后的上下文基线:used = 最近一次调用 prompt + completion。 */
export type TurnContext = {
  used_tokens: number | null;
  window_tokens: number | null;
  ratio: number | null;
  breakdown: TurnContextBreakdown | null;
};

export type TurnModelUsage = {
  model: string;
  calls: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  cost_usd: number | null;
};

/** 单轮统计快照(SSE stats 帧 / 消息回放 / 会话聚合共用)。 */
export type TurnStats = {
  model: string;
  calls: number;
  tool_calls: number;
  ttft_ms: number | null;
  first_text_ms: number | null;
  model_ms: number;
  tool_ms: number;
  generation_ms: number | null;
  /** 有效解码子集(流式 + 有效 generation_ms)的输出 token;会话级 TPS 的分子 */
  generated_tokens?: number;
  tps: number | null;
  tokens: TurnTokens;
  context: TurnContext | null;
  by_model: TurnModelUsage[];
};

/** 会话级统计聚合(GET /conversations/{id}/stats)。 */
export type ConversationStats = {
  conversation_id: string;
  turns: number;
  steps: number;
  model_ms: number;
  tool_ms: number;
  avg_ttft_ms: number | null;
  tps: number | null;
  tokens: TurnTokens;
  by_model: TurnModelUsage[];
  context: TurnContext | null;
};
