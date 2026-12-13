/**
 * run 事件流的投影派生:步骤/清单/工具/正文/进度/提问/待确认/状态栏。
 *
 * 从 `use-chat-queries` 拆出(既守文件行数上限,也让"事件 → 视图"集中一处):
 * 全部按事件数组 `useMemo`,流式增量导致的重复渲染不会反复全量扫事件。
 */
import { useMemo } from 'react';

import type { LiveToolProgress } from './live-run-status';
import { statusItemsFor, type StatusItem } from './chat-view';
import {
  eventLine,
  liveRunText,
  pendingWritesFrom,
  questionStateFrom,
  stepsFrom,
  thinkingStateFrom,
  todosFrom,
  toolCallsFrom,
} from '@/lib/presentation';
import type { RunEvent, RunStatus } from '@/lib/runs-api';

/** 展示面事件:工具进度(参数生成中/执行中),由 orchestrator 节流写入。 */
const TOOL_PROGRESS_EVENT = 'run.tool.progress.v1';
const TOOL_CALLED_EVENT = 'run.tool.called.v1';

export function useChatRunView({
  events,
  connected,
  reconnecting,
  activeRunId,
  status,
  runStatus,
}: {
  events: RunEvent[];
  connected: boolean;
  reconnecting: boolean;
  activeRunId: string | null;
  /** run 未就绪时回落 'pending';状态栏展示用。 */
  status: RunStatus;
  /** run 的真实状态(可能为空);提问投影按它判断是否还在等答案。 */
  runStatus: RunStatus | undefined;
}) {
  // 事件即投影:步骤与清单本来就是 run 事件的读模型,连上 SSE 后不必再拉端点。
  const eventSteps = useMemo(() => stepsFrom(events), [events]);
  const eventTodos = useMemo(() => todosFrom(events), [events]);
  const toolCalls = useMemo(() => toolCallsFrom(events), [events]);
  const eventLines = useMemo(
    () =>
      events.flatMap((event) => {
        const line = eventLine(event);
        if (!line || line.tone === 'neutral') return [];
        return [{ event, line }];
      }),
    [events],
  );
  // 任务执行期的实时正文:正文增量只在 run 事件流里(token.delta.v1),
  // 不能依赖 pending——任务模式收到 done 帧时 pending 就被清掉了。
  const liveRun = useMemo(() => liveRunText(events), [events]);
  // 思考状态:与对话 SSE 同一套 {kind:"status", active} 帧,只是走 run 事件流
  const thinking = useMemo(() => thinkingStateFrom(events), [events]);
  // ask_question 的挂起提问(§10.4):从 run 事件流推导,不新增后端读面。
  const question = useMemo(
    () => questionStateFrom(events, runStatus),
    [events, runStatus],
  );
  // 危险确认的待办操作明细同样只存在于事件流(run 上不落这份数据)。
  const pendingWrites = useMemo(() => pendingWritesFrom(events), [events]);

  // 最近一条工具进度(参数生成中/执行中):同一工具完成事件到了就隐藏,
  // 让"放行后没有正文增量"的那段时间也有"正在做什么"可看。
  const toolProgress = useMemo<LiveToolProgress | null>(() => {
    let progress: RunEvent | undefined;
    let called: RunEvent | undefined;
    for (const event of events) {
      if (event.type === TOOL_PROGRESS_EVENT) progress = event;
      else if (event.type === TOOL_CALLED_EVENT) called = event;
    }
    if (!progress) return null;
    if (called && called.seq > progress.seq) return null;
    const payload = progress.payload ?? {};
    return {
      name: typeof payload.name === 'string' ? payload.name : '',
      phase: payload.phase === 'generating' ? 'generating' : 'running',
      chars: typeof payload.chars === 'number' ? payload.chars : 0,
    };
  }, [events]);

  /** 事件流里最后一条事件的时间:状态行用它算"最后活动 Ns 前"。 */
  const lastEventAt = events.length
    ? (events[events.length - 1].occurred_at ?? null)
    : null;

  // 底部状态栏条目(页面外壳直接消费的视图派生)
  const statusItems = useMemo<StatusItem[]>(
    () =>
      statusItemsFor({
        eventCount: events.length,
        connected,
        reconnecting,
        activeRunId,
        status,
      }),
    [events.length, connected, reconnecting, activeRunId, status],
  );

  return {
    eventSteps,
    eventTodos,
    toolCalls,
    eventLines,
    liveRun,
    thinking,
    question,
    pendingWrites,
    toolProgress,
    lastEventAt,
    statusItems,
  };
}
