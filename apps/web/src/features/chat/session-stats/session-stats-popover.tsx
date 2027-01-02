/**
 * 会话统计面板(对齐 DSH 截图的三段结构):
 * 会话统计(轮/步、模型用时、工具用时、TTFT、TPS)
 * → Token 用量(总计、缓存命中、未缓存输入、缓存读取/写入、输出)
 * → 上下文已用(百分比 + 分段条 + 分项)。
 */
import { Gauge } from 'lucide-react';

import type { ConversationStats } from '@/lib/conversations-api';

import { ContextUsageBar } from './context-usage-bar';
import {
  formatDurationMs,
  formatPercent,
  formatTokenCount,
  formatTps,
  formatTtft,
} from './format-stats';

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <dt className="text-ha-dim">{label}</dt>
      <dd className="font-mono text-ha-text-2">{value}</dd>
    </div>
  );
}

function tokenValue(
  stats: ConversationStats | null,
  value: number | undefined,
): string {
  if (!stats || value == null) return '—';
  return `${formatTokenCount(value)} tok`;
}

export function SessionStatsPanel({
  stats,
  loading = false,
}: {
  stats: ConversationStats | null;
  loading?: boolean;
}) {
  if (!stats && loading) {
    return (
      <div
        role="dialog"
        aria-label="会话统计"
        className="w-[320px] max-w-[calc(100vw-24px)] rounded-xl border border-ha-border-strong bg-ha-panel p-4 text-[12px] text-ha-dim shadow-2xl"
      >
        加载中…
      </div>
    );
  }
  const tokens = stats?.tokens;
  return (
    <div
      role="dialog"
      aria-label="会话统计"
      className="w-[320px] max-w-[calc(100vw-24px)] rounded-xl border border-ha-border-strong bg-ha-panel p-4 text-[12px] text-ha-text shadow-2xl"
    >
      <header className="flex items-baseline justify-between gap-3">
        <h2 className="flex items-center gap-1.5 text-[13px] font-semibold">
          <Gauge
            aria-hidden="true"
            className="h-3.5 w-3.5 text-ha-accent-soft"
          />
          会话统计
        </h2>
        <span className="font-mono text-[12px] text-ha-text-2">
          {stats ? `${stats.turns} 轮 ${stats.steps} 步` : '—'}
        </span>
      </header>
      <dl className="mt-3 space-y-2">
        <Row label="模型用时" value={formatDurationMs(stats?.model_ms)} />
        <Row label="工具调用用时" value={formatDurationMs(stats?.tool_ms)} />
        <Row
          label="首 token 平均 (TTFT)"
          value={formatTtft(stats?.avg_ttft_ms)}
        />
        <Row label="输出速度 (TPS)" value={formatTps(stats?.tps)} />
      </dl>
      <div className="my-3 h-px bg-ha-border" />
      <header className="flex items-baseline justify-between gap-3">
        <h3 className="text-[13px] font-semibold">Token 用量</h3>
        <span className="font-mono text-[12px] text-ha-text-2">
          {stats ? `${formatTokenCount(tokens?.total)} tok` : '—'}
        </span>
      </header>
      <dl className="mt-3 space-y-2">
        <Row label="缓存命中" value={formatPercent(tokens?.cache_hit_rate)} />
        <Row
          label="未缓存输入"
          value={tokenValue(stats, tokens?.uncached_input)}
        />
        <Row label="缓存读取" value={tokenValue(stats, tokens?.cache_read)} />
        <Row label="缓存写入" value={tokenValue(stats, tokens?.cache_write)} />
        <Row label="输出" value={tokenValue(stats, tokens?.completion)} />
      </dl>
      <div className="my-3 h-px bg-ha-border" />
      <ContextUsageBar context={stats?.context} />
    </div>
  );
}
