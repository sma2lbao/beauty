/**
 * 顶栏「会话统计」入口:按钮 + 弹出面板。数据优先走会话统计接口,
 * 失败时用消息 stats 快照回退聚合(见 use-session-stats)。
 */
import { BarChart3 } from 'lucide-react';
import { useRef, useState } from 'react';

import { useDismissable } from '@/components/console/use-dismissable';
import type { ChatMessage } from '@/lib/conversations-api';

import { SessionStatsPanel } from './session-stats-popover';
import { useConversationStats } from './use-session-stats';

export function SessionStatsButton({
  conversationId,
  messages,
  modelId,
}: {
  conversationId: string | null;
  messages: readonly ChatMessage[];
  modelId?: string | null;
}) {
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const { stats, loading } = useConversationStats({
    conversationId,
    messages,
    modelId,
  });
  useDismissable({
    open,
    onClose: () => setOpen(false),
    containerRef,
    triggerRef,
  });
  if (!conversationId) return null;
  return (
    <div ref={containerRef} className="relative">
      <button
        ref={triggerRef}
        type="button"
        aria-label="会话统计"
        aria-haspopup="dialog"
        aria-expanded={open}
        title="会话统计"
        onClick={() => setOpen((value) => !value)}
        className="inline-flex h-[30px] items-center gap-1.5 rounded-md border border-ha-border bg-ha-panel px-2.5 text-[12px] text-ha-text-2 transition-colors hover:border-ha-border-strong hover:text-ha-text"
      >
        <BarChart3 aria-hidden="true" className="h-3.5 w-3.5" />
        <span className="hidden lg:inline">会话统计</span>
      </button>
      {open ? (
        <div className="absolute right-0 top-[calc(100%+8px)] z-50">
          <SessionStatsPanel stats={stats} loading={loading} />
        </div>
      ) : null}
    </div>
  );
}
