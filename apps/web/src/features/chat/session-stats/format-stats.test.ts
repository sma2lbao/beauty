import { describe, expect, it } from 'vitest';

import {
  clampPercent,
  contextTone,
  formatCompactTokens,
  formatCost,
  formatDurationMs,
  formatPercent,
  formatTokenCount,
  formatTps,
  formatTtft,
} from './format-stats';

describe('format-stats', () => {
  it('格式化 TTFT:毫秒 / 秒 / 空值', () => {
    expect(formatTtft(820)).toBe('820 ms');
    expect(formatTtft(2700)).toBe('2.7 秒');
    expect(formatTtft(null)).toBe('—');
    expect(formatTtft(undefined)).toBe('—');
  });

  it('格式化时长:秒 / 分秒 / 时分', () => {
    expect(formatDurationMs(2700)).toBe('2.7 秒');
    expect(formatDurationMs(65_000)).toBe('1分5秒');
    expect(formatDurationMs(904_000)).toBe('15分4秒');
    expect(formatDurationMs(3_661_000)).toBe('1时1分');
    expect(formatDurationMs(null)).toBe('—');
  });

  it('格式化 TPS 与 token 计数', () => {
    expect(formatTps(311.2)).toBe('311 tok/s');
    expect(formatTps(2.74)).toBe('2.7 tok/s');
    expect(formatTps(null)).toBe('—');
    expect(formatTokenCount(1_976_984)).toBe('1,976,984');
    expect(formatTokenCount(null)).toBe('—');
    expect(formatCompactTokens(297_000)).toBe('297K');
    expect(formatCompactTokens(1_000_000)).toBe('1M');
    expect(formatCompactTokens(1200)).toBe('1.2K');
    expect(formatCompactTokens(999)).toBe('999');
  });

  it('百分比与 clamp:超限进度条不撑破 100', () => {
    expect(formatPercent(0.97)).toBe('97%');
    expect(formatPercent(null)).toBe('—');
    expect(clampPercent(1.5)).toBe(100);
    expect(clampPercent(-0.1)).toBe(0);
    expect(clampPercent(null)).toBe(0);
  });

  it('上下文档位:80% warning、95% danger', () => {
    expect(contextTone(0.5)).toBe('normal');
    expect(contextTone(0.8)).toBe('warning');
    expect(contextTone(0.95)).toBe('danger');
    expect(contextTone(null)).toBe('normal');
  });

  it('成本:未计价返回 null,小额保留 4 位', () => {
    expect(formatCost(null)).toBeNull();
    expect(formatCost(0.0012)).toBe('$0.0012');
    expect(formatCost(1.234)).toBe('$1.23');
  });
});
