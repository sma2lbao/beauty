/**
 * 助手消息底部的本轮统计行:默认一行摘要,展开看 token 明细/耗时/按模型拆分。
 * 旧消息没有 stats 快照时不渲染。
 */
import type { TurnStats } from '@/lib/conversations-api';

import { ContextUsageBar } from './context-usage-bar';
import {
  formatDurationMs,
  formatPercent,
  formatTokenCount,
  formatTps,
  formatTtft,
} from './format-stats';

function tokenValue(value: number | null | undefined): string {
  return value == null ? '—' : `${formatTokenCount(value)} tok`;
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <dt className="text-ha-dim">{label}</dt>
      <dd className="font-mono text-ha-text-2">{value}</dd>
    </div>
  );
}

export function TurnStatsLine({ stats }: { stats: TurnStats }) {
  const tokens = stats.tokens;
  const cache = tokens.prompt > 0 ? formatPercent(tokens.cache_hit_rate) : '—';
  const summary = `TTFT ${formatTtft(stats.ttft_ms)} · ${formatTps(stats.tps)} · ${formatTokenCount(tokens.total)} tok · 缓存 ${cache}`;
  return (
    <details className="mt-1 text-[11px] text-ha-dim">
      <summary className="cursor-pointer select-none font-mono hover:text-ha-text-2">
        {summary}
      </summary>
      <div className="mt-2 space-y-3 rounded-md border border-ha-border bg-ha-panel/40 p-2.5">
        <dl className="grid grid-cols-1 gap-x-4 gap-y-1.5 sm:grid-cols-2">
          <Row label="未缓存输入" value={tokenValue(tokens.uncached_input)} />
          <Row label="缓存读取" value={tokenValue(tokens.cache_read)} />
          <Row label="缓存写入" value={tokenValue(tokens.cache_write)} />
          <Row label="输出" value={tokenValue(tokens.completion)} />
          <Row label="模型用时" value={formatDurationMs(stats.model_ms)} />
          <Row label="工具调用用时" value={formatDurationMs(stats.tool_ms)} />
          <Row label="模型调用" value={`${stats.calls} 次`} />
          <Row label="工具调用" value={`${stats.tool_calls} 次`} />
          <Row label="首正文" value={formatTtft(stats.first_text_ms)} />
        </dl>
        {stats.context ? (
          <div className="border-t border-ha-border pt-2.5">
            <ContextUsageBar context={stats.context} />
          </div>
        ) : null}
        {stats.by_model.length > 1 ? (
          <ul className="space-y-1 border-t border-ha-border pt-2.5">
            {stats.by_model.map((entry) => (
              <li
                key={entry.model}
                className="flex items-baseline justify-between gap-3"
              >
                <span className="truncate font-mono text-ha-dim">
                  {entry.model} × {entry.calls}
                </span>
                <span className="shrink-0 font-mono text-ha-text-2">
                  {formatTokenCount(entry.total_tokens)} tok
                </span>
              </li>
            ))}
          </ul>
        ) : null}
      </div>
    </details>
  );
}
