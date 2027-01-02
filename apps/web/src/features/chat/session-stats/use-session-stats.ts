/**
 * 会话统计数据层:优先取服务端聚合接口;接口未就绪/失败时用消息上的
 * stats 快照做同口径回退聚合;上下文窗口缺失时用模型目录的 context_window 补齐。
 */
import { useQuery } from '@tanstack/react-query';
import { useMemo } from 'react';

import type {
  ChatMessage,
  ConversationStats,
  TurnContext,
} from '@/lib/conversations-api';
import { conversationsApi } from '@/lib/conversations-api';
import { modelsApi } from '@/lib/models-api';
import type { ModelInfo } from '@/lib/models-api';
import { queryKeys } from '@/lib/query-keys';

import { aggregateMessageStats } from './aggregate';

function resolveContext(
  stats: ConversationStats | null,
  models: readonly ModelInfo[],
  modelId: string | null | undefined,
): TurnContext | null {
  const context = stats?.context;
  if (!context) return null;
  let windowTokens = context.window_tokens;
  if (windowTokens == null) {
    const model = modelId || stats?.by_model.at(-1)?.model || '';
    windowTokens =
      models.find((item) => item.id === model)?.context_window ?? null;
  }
  const used = context.used_tokens;
  const ratio =
    context.ratio ??
    (windowTokens && used != null ? used / windowTokens : null);
  return { ...context, window_tokens: windowTokens, ratio };
}

export function useConversationStats({
  conversationId,
  messages,
  modelId,
}: {
  conversationId: string | null;
  messages: readonly ChatMessage[];
  modelId?: string | null;
}) {
  const statsQuery = useQuery({
    queryKey: conversationId
      ? queryKeys.conversationStats(conversationId)
      : (['conversation-stats', 'idle'] as const),
    queryFn: () => conversationsApi.stats(conversationId as string),
    enabled: Boolean(conversationId),
    retry: false,
    staleTime: 15_000,
  });
  const modelsQuery = useQuery({
    queryKey: queryKeys.chatModels,
    queryFn: modelsApi.listModels,
    retry: false,
    staleTime: 60_000,
  });
  const fallback = useMemo(() => {
    if (!conversationId) return null;
    // 只有消息上确实带统计快照时才回退聚合;否则让接口结果(或加载态)说话
    const hasStats = messages.some(
      (message) => message.role === 'assistant' && message.stats,
    );
    return hasStats ? aggregateMessageStats(conversationId, messages) : null;
  }, [conversationId, messages]);
  const stats = statsQuery.data ?? fallback;
  const context = useMemo(
    () => resolveContext(stats, modelsQuery.data?.models ?? [], modelId),
    [stats, modelsQuery.data, modelId],
  );
  const resolved = useMemo(
    () => (stats ? { ...stats, context } : null),
    [stats, context],
  );
  return { stats: resolved, loading: statsQuery.isLoading && !resolved };
}
