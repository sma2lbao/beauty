/**
 * 会话统计的服务端接口失败/未返回时的回退聚合:用消息上已有的 stats 快照
 * 计算与后端 aggregate_conversation_stats 同口径的会话级结果。
 */
import type {
  ChatMessage,
  ConversationStats,
  TurnContext,
  TurnModelUsage,
  TurnStats,
  TurnTokens,
} from '@/lib/conversations-api';

function emptyTokens(): TurnTokens {
  return {
    prompt: 0,
    completion: 0,
    total: 0,
    cache_read: 0,
    cache_write: 0,
    uncached_input: 0,
    cache_hit_rate: null,
    cost_usd: null,
  };
}

function mergeByModel(turns: readonly TurnStats[]): TurnModelUsage[] {
  const merged = new Map<string, TurnModelUsage>();
  for (const turn of turns) {
    for (const entry of turn.by_model ?? []) {
      const current = merged.get(entry.model) ?? {
        model: entry.model,
        calls: 0,
        prompt_tokens: 0,
        completion_tokens: 0,
        total_tokens: 0,
        cache_read_tokens: 0,
        cache_write_tokens: 0,
        cost_usd: null,
      };
      current.calls += entry.calls;
      current.prompt_tokens += entry.prompt_tokens;
      current.completion_tokens += entry.completion_tokens;
      current.total_tokens += entry.total_tokens;
      current.cache_read_tokens += entry.cache_read_tokens;
      current.cache_write_tokens += entry.cache_write_tokens;
      if (entry.cost_usd != null) {
        current.cost_usd = (current.cost_usd ?? 0) + entry.cost_usd;
      }
      merged.set(entry.model, current);
    }
  }
  return [...merged.values()];
}

export function aggregateMessageStats(
  conversationId: string,
  messages: readonly ChatMessage[],
): ConversationStats {
  const turns = messages
    .filter((message) => message.role === 'assistant' && message.stats)
    .map((message) => message.stats as TurnStats);
  const tokens = emptyTokens();
  let modelMs = 0;
  let toolMs = 0;
  let steps = 0;
  let generationMs = 0;
  let generatedTokens = 0;
  const ttfts: number[] = [];
  let costSeen = false;
  let costTotal = 0;
  let context: TurnContext | null = null;
  for (const turn of turns) {
    tokens.prompt += turn.tokens.prompt;
    tokens.completion += turn.tokens.completion;
    tokens.total += turn.tokens.total;
    tokens.cache_read += turn.tokens.cache_read;
    tokens.cache_write += turn.tokens.cache_write;
    if (turn.tokens.cost_usd != null) {
      costSeen = true;
      costTotal += turn.tokens.cost_usd;
    }
    modelMs += turn.model_ms;
    toolMs += turn.tool_ms;
    steps += turn.tool_calls;
    if (turn.ttft_ms != null) ttfts.push(turn.ttft_ms);
    if (turn.generation_ms != null && turn.generation_ms > 0) {
      generationMs += turn.generation_ms;
      // 分子与 generation_ms 同口径(只含有效解码调用),旧后端缺字段时退回总量
      generatedTokens += turn.generated_tokens ?? turn.tokens.completion;
    }
    if (turn.context) context = turn.context;
  }
  tokens.uncached_input = Math.max(
    0,
    tokens.prompt - tokens.cache_read - tokens.cache_write,
  );
  tokens.cache_hit_rate =
    tokens.prompt > 0 ? tokens.cache_read / tokens.prompt : null;
  tokens.cost_usd = costSeen ? costTotal : null;
  return {
    conversation_id: conversationId,
    turns: turns.length,
    steps,
    model_ms: modelMs,
    tool_ms: toolMs,
    avg_ttft_ms: ttfts.length
      ? Math.round(ttfts.reduce((sum, value) => sum + value, 0) / ttfts.length)
      : null,
    tps: generationMs > 0 ? generatedTokens / (generationMs / 1000) : null,
    tokens,
    by_model: mergeByModel(turns),
    context,
  };
}
