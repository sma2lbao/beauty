import { describe, expect, it } from 'vitest';

import {
  clockTime,
  errorMessage,
  formatBytes,
  formatDuration,
  relativeTime,
} from './format.js';

describe('relativeTime', () => {
  it('空值与非法值返回空串', () => {
    expect(relativeTime(undefined)).toBe('');
    expect(relativeTime('not-a-date')).toBe('');
  });

  it('一分钟内显示「刚刚」', () => {
    expect(relativeTime(new Date(Date.now() - 5_000).toISOString())).toBe(
      '刚刚',
    );
  });
});

describe('clockTime', () => {
  it('固定 24 小时制', () => {
    const local = new Date(2026, 0, 2, 3, 4);
    expect(clockTime(local.toISOString())).toBe('03:04');
  });

  it('空值与非法值返回空串', () => {
    expect(clockTime(null)).toBe('');
    expect(clockTime('nope')).toBe('');
  });
});

describe('formatDuration', () => {
  it('毫秒 / 秒 / 分钟三档', () => {
    expect(formatDuration(120)).toBe('120ms');
    expect(formatDuration(1_200)).toBe('1.2s');
    expect(formatDuration(65_000)).toBe('1m5s');
  });

  it('空值、非法值与负数返回空串', () => {
    expect(formatDuration(null)).toBe('');
    expect(formatDuration(Number.NaN)).toBe('');
    expect(formatDuration(-1)).toBe('');
  });
});

describe('formatBytes', () => {
  it('B / KB / MB', () => {
    expect(formatBytes(0)).toBe('0 B');
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(1_024)).toBe('1.0 KB');
    expect(formatBytes(1_048_576)).toBe('1.0 MB');
  });

  it('负数与非有限值归零', () => {
    expect(formatBytes(-1)).toBe('0 B');
    expect(formatBytes(Number.POSITIVE_INFINITY)).toBe('0 B');
  });
});

describe('errorMessage', () => {
  it('Error / 字符串 / 未知值', () => {
    expect(errorMessage(new Error('boom'))).toBe('boom');
    expect(errorMessage('  bad  ')).toBe('  bad  ');
    expect(errorMessage(42)).toBe('发生未知错误,请重试');
  });
});
