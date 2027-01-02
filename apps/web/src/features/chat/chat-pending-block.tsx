/**
 * 流式发送期间的临时气泡:用户消息 + 会话内只读工具调用流水 +
 * 推理模型的思考状态 + Agent 正在产出的正文(还没有正文时给占位文案)。
 */
import { useEffect, useState } from 'react';

import { StatusDot } from '@/components/console/ui';
import { formatDuration } from '@/lib/presentation';

import { TurnStatsLine } from './session-stats/turn-stats-line';
import { formatTtft } from './session-stats/format-stats';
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
  const [now, setNow] = useState(() => performance.now());
  useEffect(() => {
    if (!active) return;
    // 只在思考进行中每秒刷新一次;初始 now 已足够算出第一秒
    const timer = setInterval(() => setNow(performance.now()), 1000);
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

/**
 * 流式期间的统计反馈:等待首 token → 首 token 用时 + 生成中 → 服务端 stats 帧。
 * 最终 TTFT/TPS 以服务端 stats 为准;这里的客户端 TTFT 只用于即时展示。
 */
function PendingStats({
  pending,
  active,
}: {
  pending: ChatPending;
  active: boolean;
}) {
  const [now, setNow] = useState(() => performance.now());
  // 只在「流进行中且尚未收到服务端 stats」时走表;失败/中断后 pending 若还在
  // 渲染,计时器必须停掉,避免挂着一个无限走的假计时。
  const ticking = active && !pending.stats;
  useEffect(() => {
    if (!ticking) return;
    const timer = setInterval(() => setNow(performance.now()), 200);
    return () => clearInterval(timer);
  }, [ticking]);
  if (pending.stats) {
    return <TurnStatsLine stats={pending.stats} />;
  }
  if (!active) return null;
  const elapsed = Math.max(0, now - pending.startedAt);
  if (pending.firstTokenAt != null) {
    return (
      <p className="font-mono text-[11px] text-ha-dim">
        首 token {formatTtft(pending.firstTokenAt - pending.startedAt)} ·
        生成中… ({(elapsed / 1000).toFixed(1)}s)
      </p>
    );
  }
  // 默认档位只有思考状态帧(reasoning 原文不下发):此时已进入模型生成阶段,
  // 不能显示「等待首 token」;最终 TTFT 仍以服务端首个真实 token 增量口径为准。
  if (pending.thinkingActive && pending.thinkingStartedAt != null) {
    const thinkingSeconds = Math.max(
      0,
      (now - pending.thinkingStartedAt) / 1000,
    );
    return (
      <p className="font-mono text-[11px] text-ha-dim">
        思考中… ({thinkingSeconds.toFixed(1)}s)
      </p>
    );
  }
  return (
    <p className="font-mono text-[11px] text-ha-dim">
      等待首 token… ({(elapsed / 1000).toFixed(1)}s)
    </p>
  );
}

export function ChatPendingBlock({
  pending,
  active = true,
}: {
  pending: ChatPending;
  /** 流是否仍在进行(sending):失败/收尾后停掉实时计时 */
  active?: boolean;
}) {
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
      <PendingStats pending={pending} active={active} />
    </>
  );
}
