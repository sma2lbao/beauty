/**
 * 执行中的实时状态行:已运行多久、最后一条事件多久以前、当前在做什么。
 *
 * 解决"放行后三十多秒没有任何帧"的观感问题:即使后端暂时没有新事件
 * (模型正在生成工具参数、或长工具在跑),秒表也在走,用户据此知道
 * 任务还活着,而不是把等待误判成卡死。
 */
import { useEffect, useState } from 'react';

import { StatusDot } from '@/components/console/ui';
import type { ThinkingState } from '@/lib/presentation';

export type LiveToolProgress = {
  name: string;
  phase: 'generating' | 'running';
  /** 参数生成阶段已产出的字符数(仅 generating 有意义)。 */
  chars: number;
};

/** 每秒重渲染一次;只在本组件挂载期间(执行中)走表。 */
function useNow(intervalMs: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(timer);
  }, [intervalMs]);
  return now;
}

/** ISO 时间 → 距今秒数;解析失败返回 null(不显示这一段)。 */
function secondsSince(
  iso: string | null | undefined,
  now: number,
): number | null {
  if (!iso) return null;
  const at = Date.parse(iso);
  if (Number.isNaN(at)) return null;
  return Math.max(0, Math.round((now - at) / 1000));
}

function formatSeconds(seconds: number): string {
  if (seconds < 60) return `${seconds}s`;
  return `${Math.floor(seconds / 60)}m${seconds % 60}s`;
}

function formatChars(chars: number): string {
  return chars >= 1024 ? `${(chars / 1024).toFixed(1)}KB` : `${chars}B`;
}

export function LiveRunStatus({
  startedAt,
  lastEventAt,
  progress,
  thinking = null,
}: {
  /** run.started_at(没有时用 created_at)。 */
  startedAt?: string | null;
  /** 事件流里最后一条事件的时间。 */
  lastEventAt?: string | null;
  /** 最近一条工具进度;下一条工具完成事件到达后由数据层置空。 */
  progress: LiveToolProgress | null;
  /** 当前思考状态(run.thinking.v1):默认只显示状态与耗时,不展示原文。 */
  thinking?: ThinkingState | null;
}) {
  const now = useNow(1000);
  const parts: string[] = [];
  if (thinking?.active) {
    const seconds = secondsSince(thinking.startedAt, now) ?? 0;
    parts.push(`正在思考… (${formatSeconds(seconds)})`);
  } else if (thinking?.startedAt && thinking.stoppedAt) {
    const start = Date.parse(thinking.startedAt);
    const stop = Date.parse(thinking.stoppedAt);
    if (!Number.isNaN(start) && !Number.isNaN(stop)) {
      parts.push(
        `已思考 ${formatSeconds(
          Math.max(0, Math.round((stop - start) / 1000)),
        )}`,
      );
    }
  }
  if (progress) {
    parts.push(
      progress.phase === 'generating'
        ? `正在生成 ${progress.name || '工具'} 参数${
            progress.chars ? `(${formatChars(progress.chars)})` : ''
          }`
        : `正在执行 ${progress.name || '工具'}`,
    );
  }
  const elapsed = secondsSince(startedAt, now);
  if (elapsed !== null) parts.push(`已运行 ${formatSeconds(elapsed)}`);
  const idle = secondsSince(lastEventAt, now);
  if (idle !== null && idle >= 2)
    parts.push(`最后活动 ${formatSeconds(idle)} 前`);

  return (
    <p
      role="status"
      className="flex items-center gap-2 text-[12px] text-ha-dim"
    >
      <StatusDot tone="info" pulse />
      <span>{parts.length ? parts.join(' · ') : '正在执行…'}</span>
    </p>
  );
}
