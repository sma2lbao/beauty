/**
 * 输入区上方的紧凑上下文仪表(LibreChat 风格):迷你进度条 + 百分比,
 * 悬停/点击查看顶栏「会话统计」面板里的完整分项。
 */
import type { ChatMessage } from '@/lib/conversations-api';

import { ContextUsageBar } from './context-usage-bar';
import { useConversationStats } from './use-session-stats';

export function ComposerContextMeter({
  conversationId,
  messages,
  modelId,
}: {
  conversationId: string | null;
  messages: readonly ChatMessage[];
  modelId?: string | null;
}) {
  const { stats } = useConversationStats({ conversationId, messages, modelId });
  if (!conversationId || !stats?.context || stats.context.used_tokens == null) {
    return null;
  }
  return (
    <div className="mx-auto mb-2 flex w-full max-w-[820px] items-center justify-end">
      <ContextUsageBar context={stats.context} compact />
    </div>
  );
}
