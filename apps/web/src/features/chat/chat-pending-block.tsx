/**
 * 流式发送期间的临时气泡:用户消息 + 会话内只读工具调用流水 +
 * 推理模型的思考过程 + Agent 正在产出的正文(还没有正文时给占位文案)。
 */
import { StatusDot } from '@/components/console/ui';
import { formatDuration } from '@/lib/presentation';

import type { ChatPending } from './use-chat-stream';
import { AgentBlock, UserBlock } from './message-bubbles';

/**
 * 思考过程块:推理模型(如 deepseek-reasoner)在正文之前的 reasoning_content。
 *
 * 思考还在进行(还没有正文)时展开并流式滚动,让静默期有反馈;正文一开始就
 * 收起成可点开的摘要,避免长思考把回答顶出视口。`open` 只在"仍在思考"时
 * 受控,之后交给用户自己展开(React 移除属性后再渲染不会覆盖用户状态)。
 */
function ThinkingBlock({
  thinking,
  streaming,
}: {
  thinking: string;
  streaming: boolean;
}) {
  if (!thinking) {
    return null;
  }
  return (
    <details
      open={streaming || undefined}
      className="rounded-lg border border-ha-border bg-ha-panel/50 px-3 py-2 text-[12px] text-ha-dim"
    >
      <summary className="cursor-pointer select-none">
        思考过程{streaming ? '(进行中…)' : ''}
      </summary>
      <div className="mt-2 max-h-60 overflow-y-auto whitespace-pre-wrap break-words leading-relaxed">
        {thinking}
      </div>
    </details>
  );
}

export function ChatPendingBlock({ pending }: { pending: ChatPending }) {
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
      <ThinkingBlock thinking={pending.thinking} streaming={!pending.reply} />
      <AgentBlock
        meta={
          pending.chatTools.length
            ? `查询了 ${pending.chatTools.length} 次`
            : pending.thinking && !pending.reply
              ? '正在思考'
              : '正在回答'
        }
        live
      >
        {pending.reply || (pending.thinking ? '正在思考…' : '正在回答…')}
      </AgentBlock>
    </>
  );
}
