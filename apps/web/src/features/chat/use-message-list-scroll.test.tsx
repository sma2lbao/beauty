import { act, fireEvent, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { useMessageListScroll } from './use-message-list-scroll';

const VIEWPORT = 400;
const CONTENT = 1000;

function Harness({
  count,
  resetKey = 'c1',
  sending = false,
}: {
  count: number;
  resetKey?: string;
  sending?: boolean;
}) {
  const { scrollRef, onScroll } = useMessageListScroll({
    resetKey,
    followOnSend: sending,
    messagesCount: count,
    eventLinesCount: 0,
    toolCallsCount: 0,
    liveRunTextLength: undefined,
    pendingReplyLength: undefined,
    questionPhase: undefined,
    questionId: undefined,
    confirmationsCount: 0,
  });
  return <div ref={scrollRef} onScroll={onScroll} data-testid="scroller" />;
}

/** jsdom 没有布局:把 scrollHeight/clientHeight 钉成固定值。 */
function stubMetrics(node: HTMLElement) {
  Object.defineProperty(node, 'scrollHeight', {
    configurable: true,
    value: CONTENT,
  });
  Object.defineProperty(node, 'clientHeight', {
    configurable: true,
    value: VIEWPORT,
  });
}

function flushFrame() {
  act(() => {
    vi.advanceTimersByTime(16);
  });
}

afterEach(() => {
  vi.useRealTimers();
});

describe('useMessageListScroll', () => {
  it('默认跟随:内容增长后贴底', () => {
    vi.useFakeTimers();
    const { getByTestId, rerender } = render(<Harness count={1} />);
    const scroller = getByTestId('scroller');
    stubMetrics(scroller);

    rerender(<Harness count={2} />);
    flushFrame();

    expect(scroller.scrollTop).toBe(CONTENT);
  });

  it('用户上滑后停止跟随:新内容不再把人拽回底部', () => {
    vi.useFakeTimers();
    const { getByTestId, rerender } = render(<Harness count={1} />);
    const scroller = getByTestId('scroller');
    stubMetrics(scroller);

    // 上滑到距底部 500px(> 48px 阈值)
    scroller.scrollTop = 100;
    fireEvent.scroll(scroller);

    rerender(<Harness count={2} />);
    flushFrame();

    expect(scroller.scrollTop).toBe(100);
  });

  it('滚回底部附近后自动恢复跟随', () => {
    vi.useFakeTimers();
    const { getByTestId, rerender } = render(<Harness count={1} />);
    const scroller = getByTestId('scroller');
    stubMetrics(scroller);

    scroller.scrollTop = 100;
    fireEvent.scroll(scroller);
    // 滚回底部(距底 0)
    scroller.scrollTop = 600;
    fireEvent.scroll(scroller);

    rerender(<Harness count={2} />);
    flushFrame();

    expect(scroller.scrollTop).toBe(CONTENT);
  });

  it('切会话无条件重新贴底(即使上一刻用户在上滑)', () => {
    vi.useFakeTimers();
    const { getByTestId, rerender } = render(<Harness count={1} />);
    const scroller = getByTestId('scroller');
    stubMetrics(scroller);

    scroller.scrollTop = 0;
    fireEvent.scroll(scroller);

    rerender(<Harness count={1} resetKey="c2" />);
    flushFrame();

    expect(scroller.scrollTop).toBe(CONTENT);
  });

  it('用户发消息时恢复跟随,发送结束不把读历史的用户拽回底部', () => {
    vi.useFakeTimers();
    const { getByTestId, rerender } = render(<Harness count={1} />);
    const scroller = getByTestId('scroller');
    stubMetrics(scroller);

    // 上滑读历史
    scroller.scrollTop = 100;
    fireEvent.scroll(scroller);

    // 自己发消息(false → true 上升沿):跳到底部看新气泡
    rerender(<Harness count={1} sending />);
    flushFrame();
    expect(scroller.scrollTop).toBe(CONTENT);

    // 又上滑,流结束后(true → false)保持不动
    scroller.scrollTop = 100;
    fireEvent.scroll(scroller);
    rerender(<Harness count={1} sending={false} />);
    flushFrame();
    expect(scroller.scrollTop).toBe(100);
  });
});
