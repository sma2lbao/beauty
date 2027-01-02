/** 会话统计展示格式化:纯函数,便于单测。 */

export const EMPTY_VALUE = '—';

export function formatTokenCount(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return EMPTY_VALUE;
  return Math.round(value).toLocaleString('en-US');
}

/** 紧凑 token:1234 → 1.2K,297000 → 297K,1000000 → 1M。 */
export function formatCompactTokens(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return EMPTY_VALUE;
  const abs = Math.abs(value);
  if (abs < 1000) return String(Math.round(value));
  if (abs < 1_000_000) {
    const k = value / 1000;
    return `${k >= 100 ? Math.round(k) : k.toFixed(1).replace(/\.0$/, '')}K`;
  }
  const m = value / 1_000_000;
  return `${m >= 100 ? Math.round(m) : m.toFixed(1).replace(/\.0$/, '')}M`;
}

/** 首 token 用时:不足 1 秒用 ms,否则保留一位小数的秒。 */
export function formatTtft(ms: number | null | undefined): string {
  if (ms == null || !Number.isFinite(ms)) return EMPTY_VALUE;
  if (ms < 1000) return `${Math.round(ms)} ms`;
  return `${(ms / 1000).toFixed(1)} 秒`;
}

/** 时长:15分4秒 / 2.7秒 / 820 ms。 */
export function formatDurationMs(ms: number | null | undefined): string {
  if (ms == null || !Number.isFinite(ms)) return EMPTY_VALUE;
  const total = Math.max(0, Math.round(ms));
  if (total < 60_000) {
    const seconds = total / 1000;
    return seconds < 10
      ? `${seconds.toFixed(1)} 秒`
      : `${Math.round(seconds)} 秒`;
  }
  const totalSeconds = Math.round(total / 1000);
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  if (hours > 0) return `${hours}时${minutes}分`;
  return `${minutes}分${seconds}秒`;
}

export function formatTps(tps: number | null | undefined): string {
  if (tps == null || !Number.isFinite(tps)) return EMPTY_VALUE;
  return tps >= 10 ? `${Math.round(tps)} tok/s` : `${tps.toFixed(1)} tok/s`;
}

export function formatPercent(ratio: number | null | undefined): string {
  if (ratio == null || !Number.isFinite(ratio)) return EMPTY_VALUE;
  return `${Math.round(ratio * 100)}%`;
}

/** 进度条百分比:clamp 到 0–100(超限不撑破容器)。 */
export function clampPercent(ratio: number | null | undefined): number {
  if (ratio == null || !Number.isFinite(ratio)) return 0;
  return Math.max(0, Math.min(100, Math.round(ratio * 100)));
}

/** 金额:未计价(null)返回 null,由调用方决定隐藏或显示「未计价」。 */
export function formatCost(usd: number | null | undefined): string | null {
  if (usd == null || !Number.isFinite(usd)) return null;
  return `$${usd.toFixed(usd < 0.01 ? 4 : 2)}`;
}

export type ContextTone = 'normal' | 'warning' | 'danger';

/** 上下文占用档位:>=95% danger,>=80% warning。 */
export function contextTone(ratio: number | null | undefined): ContextTone {
  if (ratio == null || !Number.isFinite(ratio)) return 'normal';
  if (ratio >= 0.95) return 'danger';
  if (ratio >= 0.8) return 'warning';
  return 'normal';
}
