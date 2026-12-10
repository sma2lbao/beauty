/**
 * 流式增量合帧。
 *
 * 模型输出是逐 token 下发的(后端逐帧原样转发),每个 delta 都 setState 会让
 * 整棵消息流按 token 频率重渲染、Markdown 被反复全量解析。这里把增量先累积到
 * 缓冲区,用 rAF 合并成「一帧最多一次」,再加一个最大等待兜底(后台标签页
 * rAF 会被暂停,不能让内容无限期压住)。
 *
 * 语义保证:flush() 之后缓冲区一定为空,调用方(流收尾/中断)可安全收口。
 */

/** 合并窗口上限(毫秒);rAF 被节流时由它兜底。 */
const MAX_FLUSH_DELAY_MS = 80;

export type DeltaBuffer = {
  /** 追加一个增量;同一帧内的多次追加只触发一次 apply。 */
  push: (delta: string) => void;
  /** 立即把剩余增量交给 apply(流收尾、报错、中断时调用)。 */
  flush: () => void;
};

export function createDeltaBuffer(apply: (text: string) => void): DeltaBuffer {
  let buffered = '';
  let frame: number | null = null;
  let timer: ReturnType<typeof setTimeout> | null = null;

  const cancelScheduled = () => {
    if (frame !== null) {
      cancelAnimationFrame(frame);
      frame = null;
    }
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  };

  const flush = () => {
    cancelScheduled();
    if (!buffered) {
      return;
    }
    const text = buffered;
    buffered = '';
    apply(text);
  };

  return {
    push(delta) {
      if (!delta) {
        return;
      }
      buffered += delta;
      if (frame !== null || timer !== null) {
        return;
      }
      frame = requestAnimationFrame(() => {
        frame = null;
        flush();
      });
      timer = setTimeout(() => {
        timer = null;
        flush();
      }, MAX_FLUSH_DELAY_MS);
    },
    flush,
  };
}
