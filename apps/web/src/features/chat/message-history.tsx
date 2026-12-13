/**
 * 历史消息列表(独立渲染边界)。
 *
 * 流式期间只有临时气泡在变:把它和本组件分开,并在 props 上保持稳定引用
 * (消息数组 / 附件表 / 能力目录 / 回调用 useMemo、useCallback 钉住),
 * 这样每个增量只会重渲染气泡,**历史消息的 Markdown 不会被反复全量解析**。
 */
import { memo } from 'react';

import type { Attachment, ChatMessage } from '@/lib/conversations-api';
import type { Run } from '@/lib/runs-api';

import { MessageBlock } from './message-bubbles';

export type MessageHistoryProps = {
  messages: ChatMessage[];
  /** message_id → 附件;由数据层 useMemo 维护引用稳定。 */
  attachmentsByMessage: Map<string, Attachment[]>;
  activeRunId: string | null;
  run: Run | undefined;
  toolCallsCount: number;
  mcpCatalog: { id: string; name: string }[];
  connectorName?: (provider: string) => string;
  /** 工具卡确认 / 打开文件需要的会话与回调。 */
  conversationId?: string;
  onOpenFile?: (path: string) => void;
  /** 流式/重写进行中:最后一轮的操作行禁用。 */
  busy: boolean;
  /** 就地重写失败(按消息 id 归位)。 */
  rewriteError: { messageId: string; text: string } | null;
  /** 编辑重发:写入新正文并重跑该轮。 */
  onEdit: (messageId: string, content: string) => void;
  /** 重新生成:复用上一条用户消息重跑当前轮。 */
  onRegenerate: (messageId: string, userText: string) => void;
};

export const MessageHistory = memo(function MessageHistory({
  messages,
  attachmentsByMessage,
  activeRunId,
  run,
  toolCallsCount,
  mcpCatalog,
  connectorName,
  conversationId,
  onOpenFile,
  busy,
  rewriteError,
  onEdit,
  onRegenerate,
}: MessageHistoryProps) {
  // 交互闭环(§2.2)只开放最后一轮:最后一条 user 可编辑重发,最后一条
  // assistant 可重新生成;其余历史消息不挂操作行。
  const lastMessageIndex = messages.length - 1;
  let lastUserIndex = -1;
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    if (messages[index].role === 'user') {
      lastUserIndex = index;
      break;
    }
  }
  const lastUserText = messages[lastUserIndex]?.content ?? '';

  return (
    <>
      {messages.map((message, index) => {
        const error =
          rewriteError?.messageId === message.id ? rewriteError.text : null;
        const rewrite =
          index === lastUserIndex && lastUserIndex >= 0
            ? {
                busy,
                error,
                onEdit: (content: string) => onEdit(message.id, content),
              }
            : index === lastMessageIndex && message.role === 'assistant'
              ? {
                  busy,
                  error,
                  onRegenerate: () =>
                    onRegenerate(message.id, lastUserText || message.content),
                }
              : undefined;
        return (
          <MessageBlock
            key={message.id}
            message={message}
            attachments={attachmentsByMessage.get(message.id)}
            run={
              message.run_id && message.run_id === activeRunId ? run : undefined
            }
            steps={
              message.run_id && message.run_id === activeRunId
                ? toolCallsCount
                : 0
            }
            mcpCatalog={mcpCatalog}
            connectorName={connectorName}
            conversationId={conversationId}
            onOpenFile={onOpenFile}
            rewrite={rewrite}
          />
        );
      })}
    </>
  );
});
