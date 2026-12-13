/**
 * 流式发送期间的临时气泡:用户消息 + 会话内只读工具调用流水 +
 * 推理模型的思考状态 + Agent 正在产出的正文(还没有正文时给占位文案)。
 */
import { useEffect, useState } from 'react';

import { StatusDot } from '@/components/console/ui';
import { formatDuration } from '@/lib/presentation';

import type { ChatPending } from './use-chat-stream';
import { AgentBlock, UserBlock } from './message-bubbles';

/**
 * 思考状态块(对应契约里的 L0/L1 档位)。
 *
 * 后端默认只发"开始/结束"状态,不发原文:这里显示"正在思考… (Ns)"与
 * "已思考 N 秒",不渲染推理文本。只有显式开启 raw 档位时 `thinking` 才非空,
 * 此时按折叠详情展示(仍不是默认用户面)。
 */
function ThoughtBlock({
  thinking,
  active,
  startedAt,
}: {
  thinking: string;
  active: boolean;
  startedAt: number | null;
}) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    // 只在思考进行中每秒刷新一次;初始 now 已足够算出第一秒
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [active]);

  if (!thinking && !startedAt) {
    return null;
  }
  const seconds = startedAt
    ? Math.max(1, Math.round((now - startedAt) / 1000))
    : 0;
  const label = active
    ? `正在思考… (${seconds}s)`
    : startedAt
      ? `已思考 ${seconds} 秒`
      : '思考过程';

  // 默认档位:只有状态,没有原文
  if (!thinking) {
    return (
      <div className="flex items-center gap-2 rounded-lg border border-ha-border bg-ha-panel/50 px-3 py-2 text-[12px] text-ha-dim">
        <StatusDot tone="neutral" pulse={active} />
        <span>{label}</span>
      </div>
    );
  }
  // raw 档位(调试/自托管):原文折叠展示,仍不默认展开
  return (
    <details
      open={active || undefined}
      className="rounded-lg border border-ha-border bg-ha-panel/50 px-3 py-2 text-[12px] text-ha-dim"
    >
      <summary className="cursor-pointer select-none">{label}</summary>
      <div className="mt-2 max-h-60 overflow-y-auto whitespace-pre-wrap break-words leading-relaxed">
        {thinking}
      </div>
    </details>
  );
}

export function ChatPendingBlock({ pending }: { pending: ChatPending }) {
  const thinking = pending.thinkingActive || pending.thinking;
  return (
    <>
      <UserBlock
        text={pending.user}
        attachments={pending.attachments}
        contextRefs={pending.contextRefs}
        connectors={pending.connectors}
        mcpServers={pending.mcpServers}
      />
      {pending.chatTools.length > 0 ? (
        <ol className="space-y-1.5 border-l border-ha-border pl-3">
          {pending.chatTools.map((call, index) => {
            const duration = formatDuration(call.durationMs);
            let label = call.ok
              ? '调用工具 ' + call.name
              : '工具 ' + call.name + ' 被拒绝(会话中只允许只读操作)';
            if (!call.ok && call.errorCode) {
              label = '工具 ' + call.name + ' 失败(' + call.errorCode + ')';
            }
            return (
              <li
                key={call.name + '-' + index}
                className="flex items-center gap-2 text-[12px] text-ha-dim"
              >
                <StatusDot
                  tone={call.ok ? 'success' : 'danger'}
                  pulse={
                    index === pending.chatTools.length - 1 && !pending.reply
                  }
                />
                <span className="min-w-0 truncate">
                  {label}
                  {duration ? ' · ' + duration : ''}
                </span>
              </li>
            );
          })}
        </ol>
      ) : null}
      <ThoughtBlock
        thinking={pending.thinking}
        active={pending.thinkingActive}
        startedAt={pending.thinkingStartedAt}
      />
      <AgentBlock
        meta={
          pending.chatTools.length
            ? `查询了 ${pending.chatTools.length} 次`
            : thinking && !pending.reply
              ? '正在思考'
              : '正在回答'
        }
        live
      >
        {pending.reply || (thinking ? '正在思考…' : '正在回答…')}
      </AgentBlock>
    </>
  );
}
