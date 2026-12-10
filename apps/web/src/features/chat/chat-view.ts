/**
 * 会话工作台的视图派生(纯函数,便于单测与复用)。
 *
 * 从 `use-chat-queries` 拆出:一是控制文件行数,二是这些派生只依赖入参,
 * 在 hook 里套 `useMemo` 就能避免流式增量时反复重建。
 */
import type { Attachment } from '@/lib/conversations-api';
import {
  RUN_STATUS_LABELS,
  runStatusTone,
  type Tone,
} from '@/lib/presentation';
import type { RunStatus } from '@/lib/runs-api';

export type StatusItem = { label: string; tone?: Tone };

/** 底部状态栏条目:事件数 + SSE 连接态 + 当前运行。 */
export function statusItemsFor({
  eventCount,
  connected,
  reconnecting,
  activeRunId,
  status,
}: {
  eventCount: number;
  connected: boolean;
  reconnecting: boolean;
  activeRunId: string | null;
  status: RunStatus;
}): StatusItem[] {
  const items: StatusItem[] = [
    { label: `事件 ${eventCount}` },
    {
      label: connected
        ? 'SSE 已连接'
        : reconnecting
          ? 'SSE 重连中'
          : 'SSE 未连接',
      tone: connected ? 'success' : reconnecting ? 'warning' : undefined,
    },
  ];
  if (activeRunId) {
    const tone = runStatusTone(status);
    items.push(
      { label: `运行 #${activeRunId.slice(0, 8)}` },
      {
        label: RUN_STATUS_LABELS[status],
        tone: tone === 'neutral' ? undefined : tone,
      },
    );
  }
  return items;
}

/** 附件按消息 id 分组;返回的 Map 供历史消息列表按消息取用。 */
export function groupAttachmentsByMessage(
  attachments: readonly Attachment[],
): Map<string, Attachment[]> {
  const grouped = new Map<string, Attachment[]>();
  for (const attachment of attachments) {
    if (!attachment.message_id) continue;
    const list = grouped.get(attachment.message_id) ?? [];
    list.push(attachment);
    grouped.set(attachment.message_id, list);
  }
  return grouped;
}
