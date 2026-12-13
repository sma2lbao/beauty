import { act, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { LiveRunStatus } from './live-run-status';

afterEach(() => {
  vi.useRealTimers();
});

const START = '2026-12-10T15:32:20Z';

describe('LiveRunStatus', () => {
  it('生成工具参数时显示进度与已运行时长,秒表按秒走', () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(START));
    render(
      <LiveRunStatus
        startedAt={START}
        lastEventAt={START}
        progress={{ name: 'write', phase: 'generating', chars: 1536 }}
      />,
    );

    expect(screen.getByText(/正在生成 write 参数\(1\.5KB\)/)).toBeTruthy();
    expect(screen.getByText(/已运行 0s/)).toBeTruthy();

    act(() => {
      vi.advanceTimersByTime(3000);
    });
    expect(screen.getByText(/已运行 3s/)).toBeTruthy();
    expect(screen.getByText(/最后活动 3s 前/)).toBeTruthy();
  });

  it('工具执行中显示正在执行 X', () => {
    render(
      <LiveRunStatus progress={{ name: 'grep', phase: 'running', chars: 0 }} />,
    );
    expect(screen.getByText('正在执行 grep')).toBeTruthy();
  });

  it('思考中显示开始时间与秒表', () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(START));
    render(
      <LiveRunStatus
        progress={null}
        thinking={{ active: true, startedAt: START, stoppedAt: null }}
      />,
    );
    expect(screen.getByText(/正在思考… \(0s\)/)).toBeTruthy();
    act(() => {
      vi.advanceTimersByTime(3000);
    });
    expect(screen.getByText(/正在思考… \(3s\)/)).toBeTruthy();
  });

  it('思考结束显示已思考 N 秒', () => {
    render(
      <LiveRunStatus
        progress={null}
        thinking={{
          active: false,
          startedAt: START,
          stoppedAt: '2026-12-10T15:32:23Z',
        }}
      />,
    );
    expect(screen.getByText('已思考 3s')).toBeTruthy();
  });

  it('没有任何进度与时间时退回占位文案', () => {
    render(<LiveRunStatus progress={null} />);
    expect(screen.getByText('正在执行…')).toBeTruthy();
  });
});
