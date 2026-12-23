import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import type { ComponentType, ReactNode } from 'react';
import { createElement } from 'react';
import { MemoryRouter, useLocation } from 'react-router';
import { vi } from 'vitest';

import type { ChatMessage, Conversation } from '@/lib/conversations-api';
import type { MCPServer } from '@/lib/mcp-api';
import type { Run, RunEvent } from '@/lib/runs-api';
import type { Workspace } from '@/lib/workspace-api';

/**
 * ChatPage 测试共享装置。刻意不 import 被 mock 的模块与 pages/chat:
 * 各测试文件用 vi.mock 工厂动态 import 本文件,避免模块循环。
 */

export const workspace: Workspace = {
  id: 'ws-1',
  name: '默认工作区',
  description: '自动创建:账号默认工作区',
  status: 'active',
  created_at: '2026-10-13T00:00:00+00:00',
};

export function makeConversation(
  overrides: Partial<Conversation> = {},
): Conversation {
  return {
    id: 'c1',
    title: '整理本周日程成周报',
    workspace_id: workspace.id,
    created_at: '2026-10-13T10:00:00+00:00',
    updated_at: '2026-10-13T10:05:00+00:00',
    active_run_id: 'run-1',
    ...overrides,
  };
}

export function makeMessage(overrides: Partial<ChatMessage> = {}): ChatMessage {
  return {
    id: 'm1',
    conversation_id: 'c1',
    run_id: 'run-1',
    role: 'user',
    content: '把本周日程整理成周报',
    created_at: '2026-10-13T10:01:00+00:00',
    ...overrides,
  };
}

export function makeMcpServer(overrides: Partial<MCPServer> = {}): MCPServer {
  return {
    id: 'mcp-linear',
    name: 'linear',
    transport: 'http',
    url: 'https://mcp.linear.app/mcp',
    enabled: true,
    auto_approve: false,
    has_token: false,
    token_hint: null,
    command: null,
    args: [],
    runtime: 'node',
    image: null,
    has_env: false,
    env_keys: [],
    tools_allowlist: [],
    tools: [],
    timeout_seconds: 30,
    last_status: 'ok',
    last_checked_at: null,
    last_error: null,
    has_oauth: false,
    oauth_authorized: false,
    oauth_scopes: [],
    oauth_expires_at: null,
    oauth_authorization_server: null,
    oauth_error: null,
    created_at: '2026-10-13T10:00:00+00:00',
    ...overrides,
  };
}

export function makeRun(overrides: Partial<Run> = {}): Run {
  return {
    id: 'run-1',
    title: '整理本周日程成周报',
    goal: '汇总本周日程,生成周报草稿',
    status: 'awaiting_approval',
    rounds: 0,
    attempts: 1,
    acceptance_criteria: [],
    status_reason: null,
    parent_run_id: null,
    conversation_id: 'c1',
    created_at: '2026-10-13T10:00:00+00:00',
    ...overrides,
  };
}

export function event(
  seq: number,
  type: string,
  payload: Record<string, unknown>,
): RunEvent {
  return { seq, type, payload };
}

// SSE 管道由 lib/sse 测试覆盖;这里只测"事件 → 会话"的映射与就地动作
let currentEvents: RunEvent[] = [];
export function getRunEvents(): RunEvent[] {
  return currentEvents;
}
export function setRunEvents(events: RunEvent[]): void {
  currentEvents = events;
}

/** 模拟 SSE 未连上(首帧/断线):数据层据此回落到读模型端点轮询。 */
let streamConnected = true;
export function setRunStreamConnected(value: boolean): void {
  streamConnected = value;
}

/** 把当前地址渲染出来,供「切工作区后 URL 是否保留 new=1」这类断言使用。 */
export function LocationProbe() {
  const location = useLocation();
  return createElement(
    'span',
    { 'data-testid': 'location' },
    location.pathname + location.search,
  );
}

export function createRenderPage(Page: ComponentType) {
  return function renderPage(initialEntry = '/', extra?: ReactNode) {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const view = render(
      createElement(
        QueryClientProvider,
        { client: queryClient },
        createElement(
          MemoryRouter,
          { initialEntries: [initialEntry] },
          createElement(Page),
          extra,
        ),
      ),
    );
    // queryClient 供需要手动推进缓存(如 run 终态)的用例使用
    return { ...view, queryClient };
  };
}

export function typeAndSend(text: string): void {
  fireEvent.change(screen.getByLabelText('描述下一步任务'), {
    target: { value: text },
  });
  fireEvent.click(screen.getByRole('button', { name: '发送' }));
}

/**
 * 通过 / 菜单选择能力(技能/MCP/发送方式等):底部 select 已移除,菜单是唯一入口。
 * `command` 是根菜单里的命令标签(如 '/skill'),`option` 是二级菜单里的选项文字。
 */
export async function pickCommandOption(
  command: string,
  option: string,
): Promise<void> {
  fireEvent.change(screen.getByLabelText('描述下一步任务'), {
    target: { value: command },
  });
  const root = await screen.findByRole('listbox', { name: '命令候选' });
  fireEvent.click(within(root).getByText(command));
  const submenu = await screen.findByRole('listbox', { name: '命令候选' });
  fireEvent.click(await within(submenu).findByText(option));
}

export async function setupChatTest(): Promise<void> {
  vi.clearAllMocks();
  setRunEvents([]);
  setRunStreamConnected(true);
  const { conversationsApi, streamMessage } =
    await import('@/lib/conversations-api');
  const { mcpApi } = await import('@/lib/mcp-api');
  const { skillsApi } = await import('@/lib/skills-api');
  const { workspaceApi } = await import('@/lib/workspace-api');
  const { runsApi } = await import('@/lib/runs-api');
  const { modelsApi } = await import('@/lib/models-api');

  vi.mocked(workspaceApi.workspaces).mockResolvedValue([workspace]);
  vi.mocked(workspaceApi.defaultWorkspace).mockResolvedValue(workspace);
  vi.mocked(conversationsApi.list).mockResolvedValue([makeConversation()]);
  vi.mocked(conversationsApi.create).mockResolvedValue(
    makeConversation({
      id: 'c-new',
      title: '新会话',
      active_run_id: undefined,
    }),
  );
  vi.mocked(conversationsApi.get).mockResolvedValue(makeConversation());
  vi.mocked(conversationsApi.messages).mockResolvedValue([makeMessage()]);
  // 一个启用 server + 一个停用 server:选择器只应出现前者
  vi.mocked(mcpApi.list).mockResolvedValue([
    makeMcpServer(),
    makeMcpServer({ id: 'mcp-legacy', name: '旧 server', enabled: false }),
  ]);
  vi.mocked(skillsApi.list).mockResolvedValue([]);
  vi.mocked(modelsApi.listModels).mockResolvedValue({
    default_model: 'deepseek-chat',
    models: [
      { id: 'deepseek-chat', owned_by: 'deepseek' },
      { id: 'gpt-4o-mini', owned_by: 'openai' },
    ],
  });
  // 切换模型走 PATCH;回显按 patch 合并,便于断言选择器/头部不抖动
  vi.mocked(conversationsApi.update).mockImplementation(
    async (conversationId, patch) =>
      makeConversation({ id: conversationId, ...patch }),
  );
  vi.mocked(runsApi.getPlan).mockResolvedValue({
    run_id: 'run-1',
    status: 'pending',
    plan_markdown: '',
  });
  // 默认:分流为任务(建 run),与流式端点同形状
  vi.mocked(streamMessage).mockImplementation(
    async (_conversationId, _request, handlers) => {
      handlers.onMeta?.({
        mode: 'run_created',
        message: makeMessage({
          id: 'm9',
          conversation_id: 'c-new',
          run_id: 'run-9',
          content: '把本周日程整理成周报',
        }),
        run: makeRun({
          id: 'run-9',
          status: 'awaiting_approval',
          conversation_id: 'c-new',
        }),
      });
      handlers.onDone?.({ mode: 'run_created', reply: null });
    },
  );
  vi.mocked(runsApi.get).mockResolvedValue(makeRun());
  vi.mocked(runsApi.steps).mockResolvedValue([]);
  vi.mocked(runsApi.todos).mockResolvedValue({
    todos: [],
    counts: { pending: 0, in_progress: 0, completed: 0 },
    revision: 0,
  });
  vi.mocked(runsApi.subagents).mockResolvedValue([]);
}

/* ── vi.mock 工厂:测试文件里动态 import 本文件后调用 ─────────────── */

export function conversationsModuleMock() {
  return {
    conversationsApi: {
      page: vi.fn(),
      list: vi.fn(),
      create: vi.fn(),
      get: vi.fn(),
      update: vi.fn(),
      remove: vi.fn(),
      messages: vi.fn(),
      postMessage: vi.fn(),
      confirmToolCall: vi.fn(),
      cancelToolCall: vi.fn(),
      attachments: vi.fn(async () => []),
      uploadAttachment: vi.fn(),
      downloadAttachment: vi.fn(),
    },
    streamMessage: vi.fn(),
    rewriteMessage: vi.fn(),
  };
}

/**
 * 可选模型目录 mock(C1 §6.3):默认给两个模型,选择器用例据此断言选项与 PATCH 参数。
 * 与 legacy insights `/api/models` 分开,故单独成型。
 */
export function modelsModuleMock() {
  return {
    modelsApi: {
      listModels: vi.fn(async () => ({
        default_model: 'deepseek-chat',
        models: [
          { id: 'deepseek-chat', owned_by: 'deepseek' },
          { id: 'gpt-4o-mini', owned_by: 'openai' },
        ],
      })),
    },
  };
}

export function skillsModuleMock() {
  return { skillsApi: { list: vi.fn(async () => []), get: vi.fn() } };
}

export function mcpModuleMock() {
  return { mcpApi: { list: vi.fn(async () => []) } };
}

/** 输入区 @ 连接器:默认没有任何已连接 provider。 */
export function connectorModuleMock() {
  return { connectorApi: { listProviders: vi.fn(async () => []) } };
}

/** 仓库/分支选择器目录:默认空清单,用例需要时再 mockResolvedValue。 */
export function gitRepoModuleMock() {
  return {
    gitRepoApi: {
      listRepositories: vi.fn(async () => []),
      listBranches: vi.fn(async () => []),
    },
  };
}

/** 输入区 @ 记忆:默认空清单。 */
export function memoryModuleMock() {
  return { memoryApi: { list: vi.fn(async () => []) } };
}

/** 输入区 @ 知识库文档:默认空清单。 */
export function knowledgeModuleMock() {
  return { knowledgeApi: { documents: vi.fn(async () => []) } };
}

export async function workspaceModuleMock() {
  const actual = await vi.importActual<typeof import('@/lib/workspace-api')>(
    '@/lib/workspace-api',
  );
  return {
    ...actual,
    workspaceApi: {
      workspaces: vi.fn(),
      defaultWorkspace: vi.fn(),
      // 输入区 @ 交付物:默认空列表,用例需要时再 mockResolvedValue
      artifacts: vi.fn(async () => []),
    },
  };
}

export async function runsModuleMock() {
  const actual =
    await vi.importActual<typeof import('@/lib/runs-api')>('@/lib/runs-api');
  return {
    ...actual,
    runsApi: {
      get: vi.fn(),
      getPlan: vi.fn(),
      steps: vi.fn(async () => []),
      todos: vi.fn(async () => ({
        todos: [],
        counts: { pending: 0, in_progress: 0, completed: 0 },
        revision: 0,
      })),
      approve: vi.fn(),
      reject: vi.fn(),
      confirm: vi.fn(),
      // 停止执行(S3):footer「停止执行」直接取消当前 run
      cancel: vi.fn(),
      answerRunQuestion: vi.fn(),
      // 审批前编辑计划(interaction-closure §3)
      updatePlan: vi.fn(async () => ({
        run_id: 'run-1',
        status: 'awaiting_approval',
        plan_markdown: '# 执行计划',
      })),
      artifacts: vi.fn(async () => []),
      downloadArtifact: vi.fn(),
      // 等待子代理(L2):父 run awaiting_subagent 时拉子 run 清单
      subagents: vi.fn(async () => []),
    },
  };
}

export function useRunEventsModuleMock() {
  return {
    useRunEvents: () => ({
      events: getRunEvents(),
      connected: streamConnected,
      ended: false,
    }),
  };
}
