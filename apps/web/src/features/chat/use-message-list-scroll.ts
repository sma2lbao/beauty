/**
 * 消息流滚动跟随。
 *
 * 行为:内容增长时贴底,**但用户上滑离开底部就停止跟随**(上滑即停),
 * 滚回底部附近自动恢复跟随;切会话时重新贴底。
 *
 * 实现要点:
 * - 用容器的 `scrollTop = scrollHeight` 而不是 `scrollIntoView`:
 *   scrollIntoView 会连锁滚动所有可滚动祖先,而且没有「用户是否在底部」的概念;
 * - 滚动请求用 rAF 合并成一帧最多一次——流式增量每帧都变,不合并就是
 *   每个 token 一次滚动 + 一次强制同步布局;
 * - 跟随状态放 ref:滚动本身不该触发 React 渲染。
 */
import { useCallback, useEffect, useRef } from 'react';
import type { RefObject } from 'react';

/** 距底部多少像素内视为「跟随中」;用户上滑超过该距离即停止跟随。 */
const FOLLOW_THRESHOLD_PX = 48;

export type MessageListScroll = {
  /** 绑定到滚动容器(overflow-y-auto 的 div)。 */
  scrollRef: RefObject<HTMLDivElement | null>;
  /** 绑定到容器的 onScroll:维护是否继续跟随。 */
  onScroll: () => void;
};

export function useMessageListScroll({
  resetKey,
  followOnSend = false,
  messagesCount,
  eventLinesCount,
  toolCallsCount,
  liveRunTextLength,
  pendingReplyLength,
  questionPhase,
  questionId,
  confirmationsCount,
}: {
  /** 会话/运行切换键:变化时无条件重新贴底。 */
  resetKey: string | null;
  /**
   * 用户刚发出新一轮消息(发送中为 true)。
   * 只在 false → true 的上升沿恢复跟随:上滑读历史时自己发消息要能看到新气泡,
   * 但流式结束(false)不该把还在读历史的用户拽回底部。
   */
  followOnSend?: boolean;
  messagesCount: number;
  eventLinesCount: number;
  toolCallsCount: number;
  liveRunTextLength: number | undefined;
  pendingReplyLength: number | undefined;
  questionPhase: string | undefined;
  questionId: string | undefined;
  confirmationsCount: number;
}): MessageListScroll {
  const scrollRef = useRef<HTMLDivElement | null>(null);
  /** 是否跟随底部;用户上滑置 false,滚回底部附近恢复。 */
  const followingRef = useRef(true);
  const frameRef = useRef<number | null>(null);
  /** followOnSend 的上一帧值:用于识别上升沿。 */
  const sendActiveRef = useRef(followOnSend);

  const scrollToBottom = useCallback(() => {
    if (!followingRef.current || frameRef.current !== null) {
      return;
    }
    frameRef.current = requestAnimationFrame(() => {
      frameRef.current = null;
      // 排队期间用户可能已经上滑:再确认一次,别把人拽回去
      if (!followingRef.current) {
        return;
      }
      const node = scrollRef.current;
      if (node) {
        node.scrollTop = node.scrollHeight;
      }
    });
  }, []);

  // 切会话/切运行:重新跟随并贴底
  useEffect(() => {
    followingRef.current = true;
    scrollToBottom();
  }, [resetKey, scrollToBottom]);

  // 用户刚发消息:恢复跟随,让新一轮的气泡在视野里
  useEffect(() => {
    const started = followOnSend && !sendActiveRef.current;
    sendActiveRef.current = followOnSend;
    if (started) {
      followingRef.current = true;
      scrollToBottom();
    }
  }, [followOnSend, scrollToBottom]);

  useEffect(() => {
    scrollToBottom();
  }, [
    messagesCount,
    eventLinesCount,
    toolCallsCount,
    liveRunTextLength,
    pendingReplyLength,
    questionPhase,
    questionId,
    confirmationsCount,
    scrollToBottom,
  ]);

  useEffect(
    () => () => {
      if (frameRef.current !== null) {
        cancelAnimationFrame(frameRef.current);
      }
    },
    [],
  );

  const onScroll = useCallback(() => {
    const node = scrollRef.current;
    if (!node) {
      return;
    }
    const distance = node.scrollHeight - node.scrollTop - node.clientHeight;
    followingRef.current = distance <= FOLLOW_THRESHOLD_PX;
  }, []);

  return { scrollRef, onScroll };
}
