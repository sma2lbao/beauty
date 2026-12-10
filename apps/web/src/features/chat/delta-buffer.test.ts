import { afterEach, describe, expect, it, vi } from 'vitest';

import { createDeltaBuffer } from './delta-buffer';

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('createDeltaBuffer', () => {
  it('同一帧内多次增量合并成一次 apply', () => {
    vi.useFakeTimers();
    const apply = vi.fn();
    const buffer = createDeltaBuffer(apply);

    buffer.push('前');
    buffer.push('中');
    buffer.push('后');
    expect(apply).not.toHaveBeenCalled();

    vi.advanceTimersByTime(16);
    expect(apply).toHaveBeenCalledTimes(1);
    expect(apply).toHaveBeenCalledWith('前中后');

    // 后续帧没有新增量:不再触发
    vi.advanceTimersByTime(200);
    expect(apply).toHaveBeenCalledTimes(1);
  });

  it('flush 立即落地并清空缓冲', () => {
    vi.useFakeTimers();
    const apply = vi.fn();
    const buffer = createDeltaBuffer(apply);

    buffer.push('a');
    buffer.flush();
    expect(apply).toHaveBeenCalledWith('a');

    // 空缓冲再 flush 不产生空串回调
    buffer.flush();
    expect(apply).toHaveBeenCalledTimes(1);
  });

  it('rAF 被节流(后台标签页)时按最大等待兜底', () => {
    vi.useFakeTimers();
    // 模拟 rAF 永不回调
    vi.stubGlobal('requestAnimationFrame', () => 1);
    vi.stubGlobal('cancelAnimationFrame', () => {});
    const apply = vi.fn();
    const buffer = createDeltaBuffer(apply);

    buffer.push('x');
    vi.advanceTimersByTime(80);
    expect(apply).toHaveBeenCalledWith('x');
  });
});
