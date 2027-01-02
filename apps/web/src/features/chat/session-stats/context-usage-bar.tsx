/**
 * 上下文用量进度条 + 分项图例(系统提示词 / 工具定义 / 对话消息 / 其他)。
 * 宽度按「已用 token / 窗口」绘制并 clamp 到 0–100%;窗口未知时按已用 token 归一。
 */
import type { TurnContext } from '@/lib/conversations-api';

import {
  clampPercent,
  contextTone,
  formatCompactTokens,
  formatPercent,
} from './format-stats';

const SEGMENTS = [
  { key: 'system_prompt', label: '系统提示词', bar: 'bg-ha-ghost' },
  { key: 'tool_definitions', label: '工具定义', bar: 'bg-ha-accent-soft' },
  { key: 'conversation_messages', label: '对话消息', bar: 'bg-ha-accent' },
  { key: 'other', label: '其他', bar: 'bg-ha-muted' },
] as const;

const TONE_TEXT = {
  normal: 'text-ha-text-2',
  warning: 'text-ha-warning',
  danger: 'text-ha-danger',
} as const;

export function ContextUsageBar({
  context,
  compact = false,
}: {
  context: TurnContext | null | undefined;
  compact?: boolean;
}) {
  if (!context || context.used_tokens == null) {
    if (compact) return null;
    return <p className="text-[11px] text-ha-dim">暂无上下文数据</p>;
  }
  const used = Math.max(0, context.used_tokens);
  const windowTokens =
    context.window_tokens && context.window_tokens > 0
      ? context.window_tokens
      : null;
  const denominator = windowTokens ?? (used || 1);
  const ratio = context.ratio ?? used / denominator;
  const percent = clampPercent(ratio);
  const tone = contextTone(ratio);
  const breakdown = context.breakdown;
  const rawSegments = SEGMENTS.map((segment) => ({
    ...segment,
    tokens: breakdown ? Number(breakdown[segment.key] ?? 0) : 0,
  })).filter((segment) => segment.tokens > 0);
  const breakdownTotal = rawSegments.reduce(
    (sum, segment) => sum + segment.tokens,
    0,
  );
  // 分项合计是 prompt_tokens,used = prompt + completion:按比例放大到 used
  const scale = breakdownTotal > 0 && used > 0 ? used / breakdownTotal : 0;
  const usedWidth = Math.min(100, (used / denominator) * 100);

  const bar = (
    <div
      role="progressbar"
      aria-label="上下文用量"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={windowTokens ? percent : undefined}
      className="flex h-1.5 w-full overflow-hidden rounded-full bg-ha-panel-2"
    >
      {rawSegments.length > 0 ? (
        rawSegments.map((segment) => (
          <div
            key={segment.key}
            className={segment.bar}
            style={{
              width: `${Math.min(100, (segment.tokens * scale * 100) / denominator)}%`,
            }}
          />
        ))
      ) : usedWidth > 0 ? (
        <div className="bg-ha-accent" style={{ width: `${usedWidth}%` }} />
      ) : null}
    </div>
  );

  if (compact) {
    return (
      <div className="flex items-center gap-2 text-[11px] text-ha-dim">
        <span className={TONE_TEXT[tone]}>上下文</span>
        <div className="w-20">{bar}</div>
        <span className={`font-mono ${TONE_TEXT[tone]}`}>
          {windowTokens
            ? formatPercent(ratio)
            : `~${formatCompactTokens(used)}`}
        </span>
      </div>
    );
  }

  return (
    <section aria-label="上下文用量">
      <header className="flex items-baseline justify-between gap-3 text-[12px]">
        <span className={`font-medium ${TONE_TEXT[tone]}`}>
          上下文已用 {windowTokens ? formatPercent(ratio) : ''}
        </span>
        <span className="font-mono text-ha-text-2">
          ~{formatCompactTokens(used)}
          {windowTokens ? ` / ${formatCompactTokens(windowTokens)}` : ''}
        </span>
      </header>
      <div className="mt-2">{bar}</div>
      {tone !== 'normal' ? (
        <p className={`mt-1.5 text-[11px] ${TONE_TEXT[tone]}`}>
          {tone === 'danger' ? '上下文即将占满' : '上下文接近上限'}
        </p>
      ) : null}
      {rawSegments.length > 0 ? (
        <ul className="mt-3 space-y-1.5 text-[11px]">
          {rawSegments.map((segment) => (
            <li
              key={segment.key}
              className="flex items-center justify-between gap-3"
            >
              <span className="flex items-center gap-2 text-ha-dim">
                <span
                  className={`h-2 w-2 shrink-0 rounded-sm ${segment.bar}`}
                />
                {segment.label}
              </span>
              <span className="font-mono text-ha-text-2">
                ~{formatCompactTokens(Math.round(segment.tokens * scale))}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      {breakdown?.estimated ? (
        <p className="mt-2 text-[10px] text-ha-faint">
          分项为估算值,按已用上下文等比归一
        </p>
      ) : null}
    </section>
  );
}
