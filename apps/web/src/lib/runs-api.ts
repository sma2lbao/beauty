/**
 * 运行控制台的数据层:agent-orchestrator 的 API 契约(架构 §6)。
 *
 * 类型定义已拆到 `./runs-types`(W5 R-49),本文件只保留:
 * - `runsApi`:HTTP 客户端(统一错误契约见 @/lib/http);
 * - SSE 订阅与事件合并(`parseEventFrame` / `mergeEvents` / `streamRunEvents`)。
 *
 * 环境变量(见 apps/web/.env.example):
 * - `VITE_RUNS_API_URL`:后端基址;留空走同源(Vite dev 由 vite.config.ts 代理到 :8002);
 * - 鉴权头由 `@/lib/auth` 决定(`dev` 临时账号头 / `token` / `session`)。
 */
import { ApiError, createHttpClient, isUnauthorized } from '@/lib/http';
import { connectSse } from '@/lib/sse';
import { runsBase as BASE } from '@/config/env';
import type { ApprovalGrant } from './approval-api';
import type {
  Run,
  RunListParams,
  RunPage,
  Plan,
  RunEvent,
  RunStep,
  RunItem,
  RunTodos,
  Subagent,
  RunUsage,
  RunScore,
  RunAnswerPayload,
  RunAnswerAccepted,
  RunCheckpoint,
  RunSideEffect,
  RewindInput,
  ForkInput,
  Artifact,
  ArtifactMeta,
  Instruction,
} from './runs-types';

export * from './runs-types';

/** 统一错误契约与请求封装见 @/lib/http;这里保留同名再导出,老的引用不用改。 */
export { ApiError, isUnauthorized };

const http = createHttpClient(BASE);

export const runsApi = {
  /**
   * 分页列表(看板与侧栏共用):keyset 游标翻页,可按标题/目标搜索。
   * 兼容滚动升级:旧版后端返回 Run[],这里统一归一化成 RunPage。
   */
  list: async (params: RunListParams = {}): Promise<RunPage> => {
    const search = new URLSearchParams();
    search.set('limit', String(params.limit ?? 50));
    const q = params.q?.trim();
    if (q) search.set('q', q);
    if (params.cursor) search.set('cursor', params.cursor);
    const data = await http.request<RunPage | Run[]>(
      `/api/v1/runs?${search.toString()}`,
    );
    return Array.isArray(data) ? { items: data, next_cursor: null } : data;
  },
  create: (body: {
    title: string;
    goal: string;
    acceptance_criteria: string[];
    /** 超时秒数:省略 = 平台默认,0 = 不限(后端 ge 0 le 604800)。 */
    timeout_seconds?: number;
    /** 调度优先级:-100..100,省略按 0(普通)。 */
    priority?: number;
  }) =>
    http.request<Run>('/api/v1/runs', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  get: (runId: string) => http.request<Run>(`/api/v1/runs/${runId}`),
  getPlan: (runId: string) => http.request<Plan>(`/api/v1/runs/${runId}/plan`),
  events: (runId: string) =>
    http.request<RunEvent[]>(`/api/v1/runs/${runId}/events`),
  /** 节点级步骤投影:独立于事件流(表内 seq 有空洞是正常的,别按连续 id 判断)。 */
  steps: (runId: string) =>
    http.request<RunStep[]>(`/api/v1/runs/${runId}/steps`),
  /**
   * 过程项投影(P1-D):`run.item.v1` 按 item_id 合并成「每项一条」。
   * 无 item 事件的旧 run 返回空数组,不是 404;不进 SSE,由前端轮询。
   */
  items: (runId: string) =>
    http.request<RunItem[]>(`/api/v1/runs/${runId}/items`),
  /** 任务清单投影:空清单是合法结果(旧 run/没调用过 todo 工具),不是错误。 */
  todos: (runId: string) =>
    http.request<RunTodos>(`/api/v1/runs/${runId}/todos`),
  /**
   * 子代理列表(P1-E §8):父 run 派生出的子代理 run,按创建时间升序。
   * 空数组合法(没有子代理);子代理详情沿用 `/runs/{id}` 同一套接口。
   */
  subagents: (runId: string) =>
    http.request<Subagent[]>(`/api/v1/runs/${runId}/subagents`),
  /** 用量汇总(§9):该 run 自身的调用次数与 token;无用量返回零值。 */
  usage: (runId: string) =>
    http.request<RunUsage>(`/api/v1/runs/${runId}/usage`),
  /**
   * 评分(人工点赞/点踩):同时落 `run.score.v1` 事件,开 Langfuse 时
   * 后端在提交后 best-effort 推送到 trace;空数组是合法结果(还没人评分)。
   */
  scores: (runId: string) =>
    http.request<RunScore[]>(`/api/v1/runs/${runId}/scores`),
  createScore: (runId: string, body: { name?: string; value: number }) =>
    http.request<RunScore>(`/api/v1/runs/${runId}/scores`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  generatePlan: (runId: string) =>
    http.request<Plan>(`/api/v1/runs/${runId}/plan`, { method: 'POST' }),
  updatePlan: (runId: string, planMarkdown: string) =>
    http.request<Plan>(`/api/v1/runs/${runId}/plan`, {
      method: 'PATCH',
      body: JSON.stringify({ plan_markdown: planMarkdown }),
    }),
  approve: (runId: string) =>
    http.request<Run>(`/api/v1/runs/${runId}/approve`, { method: 'POST' }),
  reject: (runId: string, reason: string) =>
    http.request<Run>(`/api/v1/runs/${runId}/reject`, {
      method: 'POST',
      body: JSON.stringify({ reason }),
    }),
  /**
   * 危险操作确认(§5):grant 只在 approve 且非 once 时落授权;reject 忽略它。
   * body 里省略 undefined 键,保持既有请求形状不变。
   */
  confirm: (
    runId: string,
    action: 'approve' | 'reject',
    reason?: string,
    grant?: ApprovalGrant,
  ) =>
    http.request<Run>(`/api/v1/runs/${runId}/confirm`, {
      method: 'POST',
      body: JSON.stringify({ action, reason, grant }),
    }),
  /**
   * 回答/跳过挂起提问(ask_question,§10.5):202 返回更新后的 run。
   *
   * 409 的 `run.question_mismatch` / `run.question_expired` /
   * `run.invalid_state` 由展示层翻译成用户能读懂的提示;重复提交幂等。
   */
  answerRunQuestion: (runId: string, body: RunAnswerPayload) =>
    http.request<RunAnswerAccepted>(`/api/v1/runs/${runId}/answer`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  /**
   * 协作式取消:落 cancelled 终态并撤掉排队中的 job。执行中的那次节点会跑完
   * (已发出的工具调用不打断),下一个节点边界抛 RunCancelled 停下(S3);
   * 终态(completed/failed/cancelled)调用回 409。
   */
  cancel: (runId: string, reason?: string) =>
    http.request<Run>(`/api/v1/runs/${runId}/cancel`, {
      method: 'POST',
      body: JSON.stringify(reason ? { reason } : {}),
    }),
  /** blocked → 新 attempt 重回审批闸(计划保留,§6.2);返回更新后的计划。 */
  resume: (runId: string) =>
    http.request<Plan>(`/api/v1/runs/${runId}/resume`, { method: 'POST' }),
  /** failed → 另起一跑并继承目标/验收标准/已批准计划(§6.2);返回**新 run**。 */
  retry: (runId: string) =>
    http.request<Run>(`/api/v1/runs/${runId}/retry`, { method: 'POST' }),
  /** 旧端点:主文本交付物(带 content),仅为兼容保留。 */
  artifact: (runId: string) =>
    http.request<Artifact>(`/api/v1/runs/${runId}/artifact`),
  /** 交付物列表:报告 + 真实文件(截图/文档等),只有元数据。 */
  artifacts: (runId: string) =>
    http.request<ArtifactMeta[]>(`/api/v1/runs/${runId}/artifacts`),
  /** 下载交付物二进制:返回 Blob,文件名/MIME 由列表元数据决定。 */
  downloadArtifact: (runId: string, artifactId: string): Promise<Blob> =>
    http.blob(`/api/v1/runs/${runId}/artifacts/${artifactId}/download`),
  instructions: (runId: string) =>
    http.request<Instruction[]>(`/api/v1/runs/${runId}/instructions`),
  queueInstruction: (runId: string, content: string) =>
    http.request<Instruction>(`/api/v1/runs/${runId}/instructions`, {
      method: 'POST',
      body: JSON.stringify({ content }),
    }),
  /**
   * 图检查点列表(P1-C):最新在前。空数组合法(旧 run 尚无 checkpoint),
   * 只读、不写审计;run 不存在沿用 run.not_found。
   */
  checkpoints: (runId: string, limit = 50) =>
    http.request<RunCheckpoint[]>(
      `/api/v1/runs/${runId}/checkpoints?limit=${limit}`,
    ),
  /**
   * 回退前的外部副作用台账(S5):只读投影 run.tool.called.v1 里的写工具调用。
   * 空数组合法(还没写过外部状态);rewind/fork 带写未确认会 409 同一份明细。
   */
  sideEffects: (runId: string) =>
    http.request<RunSideEffect[]>(`/api/v1/runs/${runId}/side-effects`),
  /** 回退到检查点(P1-C):仅终态可回退,运行中需先 cancel;409 见 checkpoint 错误文案。 */
  rewind: (runId: string, body: RewindInput) =>
    http.request<Run>(`/api/v1/runs/${runId}/rewind`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  /** 从检查点分叉(P1-C):返回**新 run**(201),旧 run 不受影响。 */
  fork: (runId: string, body: ForkInput) =>
    http.request<Run>(`/api/v1/runs/${runId}/fork`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
};

/**
 * 解析一个 SSE 帧。后端把 `RunEventRead` JSON 放进 data 行,
 * 所以事件本身自带 seq/type;`stream.end` 帧没有 seq,返回 null。
 */
export function parseEventFrame(frame: string): RunEvent | null {
  const data = frame
    .split('\n')
    .filter((line) => line.startsWith('data: '))
    .map((line) => line.slice(6))
    .join('\n');
  if (!data) {
    return null;
  }
  try {
    const parsed = JSON.parse(data) as Partial<RunEvent>;
    if (typeof parsed.seq !== 'number' || typeof parsed.type !== 'string') {
      return null;
    }
    return {
      seq: parsed.seq,
      type: parsed.type,
      payload: parsed.payload ?? {},
      occurred_at: parsed.occurred_at,
    };
  } catch {
    return null;
  }
}

/**
 * 按 seq 去重并升序合并(SSE 可能重放,断线重连会从游标续传)。
 *
 * 正常顺序到达时直接 append——每一步都 copy+sort 整个数组会让长 run 变成
 * O(n² log n),而且数组引用每次都变,下游派生/memo 全部失效。
 * 只有重放导致的乱序才退回排序;重复事件原样返回旧数组(不触发重渲染)。
 */
export function mergeEvents(
  current: readonly RunEvent[],
  incoming: RunEvent,
): RunEvent[] {
  const last = current[current.length - 1];
  if (last !== undefined && incoming.seq > last.seq) {
    return [...current, incoming];
  }
  if (current.some((event) => event.seq === incoming.seq)) {
    return current as RunEvent[];
  }
  return [...current, incoming].sort((left, right) => left.seq - right.seq);
}

/**
 * 订阅 run 的 SSE 事件流;`signal` 中断即断开连接。
 *
 * `includeSteps` 让服务端连同 `run.step.v1` 一起推(默认滤掉、走 /steps 读模型)。
 * 会话工作台开着它,步骤与清单就能随事件到达即时渲染,不再按 1.5s 轮询投影端点。
 */
export async function streamRunEvents(
  runId: string,
  handlers: {
    onEvent: (event: RunEvent) => void;
    onOpen?: () => void;
    /** 服务端正常结束(stream.end);网络异常会抛错,不会走这里。 */
    onEnd?: () => void;
    /** 断线重连游标:上一次收到的最大 seq,作为 Last-Event-ID。 */
    lastEventId?: number | null;
    /** 是否连同步骤事件(run.step.v1)一起订阅;默认 false,与审计视图一致。 */
    includeSteps?: boolean;
    signal?: AbortSignal;
  },
): Promise<void> {
  const query = handlers.includeSteps ? '?include_steps=1' : '';
  await connectSse(`${BASE}/api/v1/runs/${runId}/events/stream${query}`, {
    lastEventId: handlers.lastEventId,
    signal: handlers.signal,
    onOpen: handlers.onOpen,
    mapError: (response) =>
      new ApiError(
        response.status,
        'stream_failed',
        `事件流连接失败(${response.status})`,
      ),
    onFrame: (frame) => {
      const event = parseEventFrame(frame.raw);
      if (event) {
        handlers.onEvent(event);
      }
    },
    onEnd: handlers.onEnd,
    // 没有 stream.end 就断开:当作网络中断,交给调用方重连(带 Last-Event-ID)。
    onInterrupted: () => {
      throw new ApiError(0, 'stream.interrupted', '事件流意外中断');
    },
  });
}
