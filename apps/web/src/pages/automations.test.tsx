import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type {
  Automation,
  AutomationCreated,
  AutomationOccurrence,
  AutomationTrigger,
} from '@/lib/automations-api';
import { ApiError, automationsApi } from '@/lib/automations-api';

import { AutomationsPage } from './automations';

vi.mock('@/lib/automations-api', async () => {
  const actual = await vi.importActual<typeof import('@/lib/automations-api')>(
    '@/lib/automations-api',
  );
  return {
    ...actual,
    automationsApi: {
      list: vi.fn(),
      get: vi.fn(),
      create: vi.fn(),
      update: vi.fn(),
      archive: vi.fn(),
      pause: vi.fn(),
      resume: vi.fn(),
      runNow: vi.fn(),
      addTrigger: vi.fn(),
      updateTrigger: vi.fn(),
      deleteTrigger: vi.fn(),
      rotateToken: vi.fn(),
      occurrences: vi.fn(),
      preview: vi.fn(),
    },
  };
});

const cronTrigger: AutomationTrigger = {
  id: 'tr1',
  automation_id: 'a1',
  kind: 'cron',
  enabled: true,
  cron_expr: '0 8 * * *',
  timezone: 'Asia/Shanghai',
  run_at: null,
  event_type: null,
  event_filter: {},
  misfire_policy: 'skip',
  coalesce_window_seconds: 0,
  token_prefix: null,
  has_token: false,
  next_run_at: '2026-12-28T00:00:00+00:00',
  token_last_used_at: null,
  created_at: '2026-12-27T00:00:00+00:00',
  updated_at: '2026-12-27T00:00:00+00:00',
};

const apiTrigger: AutomationTrigger = {
  ...cronTrigger,
  id: 'tr2',
  kind: 'api',
  cron_expr: null,
  timezone: null,
  has_token: true,
  token_prefix: 'atr_demo',
};

const occurrence: AutomationOccurrence = {
  id: 'o1',
  automation_id: 'a1',
  trigger_id: 'tr1',
  trigger_source: 'cron',
  scheduled_for: '2026-12-27T00:00:00+00:00',
  title: '自动:每日简报',
  goal: '写简报',
  status: 'succeeded',
  run_id: 'r1',
  depth: 0,
  attempts: 1,
  error_code: null,
  error_message: null,
  queued_at: null,
  dispatched_at: '2026-12-27T00:00:01+00:00',
  finished_at: '2026-12-27T00:01:00+00:00',
  created_at: '2026-12-27T00:00:00+00:00',
};

const automation: Automation = {
  id: 'a1',
  name: '每日简报',
  description: '摘要',
  status: 'active',
  paused_reason: null,
  title_template: '{{automation.name}}',
  goal_template: '写简报',
  triggers: [cronTrigger, apiTrigger],
  skill_id: null,
  model: null,
  workspace_id: null,
  repo_ref: null,
  mcp_server_ids: [],
  connector_providers: [],
  timeout_seconds: null,
  token_budget: 100000,
  cost_budget_usd: null,
  max_concurrent_runs: 1,
  max_queue_depth: 0,
  overflow_policy: 'skip',
  rate_limit_max_invocations: 50,
  rate_limit_window_seconds: 3600,
  auto_approve_plan: true,
  notify_channels: ['in_app'],
  consecutive_failures: 0,
  backoff_until: null,
  next_run_at: '2026-12-28T00:00:00+00:00',
  last_triggered_at: null,
  latest_occurrence: occurrence,
  created_at: '2026-12-27T00:00:00+00:00',
  updated_at: '2026-12-27T00:00:00+00:00',
};

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <AutomationsPage />
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

async function openDetail() {
  renderPage();
  const name = await screen.findByText('每日简报');
  fireEvent.click(name);
  await waitFor(() => expect(automationsApi.get).toHaveBeenCalledWith('a1'));
  expect(await screen.findByText('触发记录')).toBeTruthy();
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(automationsApi.list).mockResolvedValue({
    items: [automation],
    next_cursor: null,
  });
  vi.mocked(automationsApi.get).mockResolvedValue(automation);
  vi.mocked(automationsApi.occurrences).mockResolvedValue({
    items: [occurrence],
    next_cursor: null,
  });
  vi.mocked(automationsApi.pause).mockResolvedValue({
    ...automation,
    status: 'paused',
    paused_reason: 'user',
  });
  vi.mocked(automationsApi.resume).mockResolvedValue(automation);
  vi.mocked(automationsApi.runNow).mockResolvedValue({
    occurrence_id: 'o2',
    status: 'pending',
  });
  vi.mocked(automationsApi.updateTrigger).mockResolvedValue({
    ...cronTrigger,
    enabled: false,
  });
  vi.mocked(automationsApi.addTrigger).mockResolvedValue({
    ...apiTrigger,
    id: 'tr3',
    token: 'atr_newtoken',
  });
  vi.mocked(automationsApi.deleteTrigger).mockResolvedValue(undefined);
  vi.mocked(automationsApi.rotateToken).mockResolvedValue({
    ...apiTrigger,
    token: 'atr_rotated',
  });
  vi.mocked(automationsApi.preview).mockResolvedValue({
    next_runs: ['2026-12-29T01:30:00+00:00', '2026-12-30T01:30:00+00:00'],
  });
  vi.mocked(automationsApi.archive).mockResolvedValue(undefined);
});

describe('AutomationsPage', () => {
  it('展示列表并可打开详情查看触发记录', async () => {
    await openDetail();
    expect(await screen.findByText('自动:每日简报')).toBeTruthy();
    expect(await screen.findByText('查看 run')).toBeTruthy();
    expect(screen.getByText('Token atr_demo…')).toBeTruthy();
  });

  it('详情抽屉支持暂停/立即运行/触发开关/轮换 token/删除与新增触发器', async () => {
    await openDetail();
    fireEvent.click(screen.getAllByRole('button', { name: '暂停' }).at(-1)!);
    await waitFor(() =>
      expect(automationsApi.pause).toHaveBeenCalledWith('a1'),
    );

    fireEvent.click(
      screen.getAllByRole('button', { name: '立即运行' }).at(-1)!,
    );
    await waitFor(() =>
      expect(automationsApi.runNow).toHaveBeenCalledWith('a1'),
    );

    const toggles = screen.getAllByRole('checkbox');
    fireEvent.click(toggles[0]);
    await waitFor(() =>
      expect(automationsApi.updateTrigger).toHaveBeenCalledWith('a1', 'tr1', {
        enabled: false,
      }),
    );
    fireEvent.click(screen.getByTitle('轮换 token'));
    await waitFor(() =>
      expect(automationsApi.rotateToken).toHaveBeenCalledWith('a1', 'tr2'),
    );
    await waitFor(() => expect(screen.getByText('atr_rotated')).toBeTruthy());
    fireEvent.click(screen.getAllByTitle('删除触发器')[0]);
    await waitFor(() =>
      expect(automationsApi.deleteTrigger).toHaveBeenCalledWith('a1', 'tr1'),
    );

    fireEvent.change(screen.getByLabelText('新增触发器类型'), {
      target: { value: 'cron' },
    });
    fireEvent.click(screen.getByRole('button', { name: '添加触发器' }));
    fireEvent.change(await screen.findByLabelText('cron 表达式'), {
      target: { value: '15 7 * * *' },
    });
    fireEvent.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() =>
      expect(automationsApi.addTrigger).toHaveBeenCalledWith(
        'a1',
        expect.objectContaining({
          kind: 'cron',
          cron_expr: '15 7 * * *',
          misfire_policy: 'skip',
        }),
      ),
    );
    await waitFor(() => expect(screen.getByText('atr_newtoken')).toBeTruthy());
  });

  it('详情抽屉可完整编辑已有触发器字段并预览 cron 触发时间', async () => {
    await openDetail();
    fireEvent.click(screen.getAllByTitle('编辑触发器')[0]);
    const cronInput = await screen.findByLabelText('cron 表达式');
    fireEvent.change(cronInput, { target: { value: '30 9 * * *' } });
    fireEvent.change(screen.getByLabelText('时区'), {
      target: { value: 'UTC' },
    });
    fireEvent.click(screen.getByRole('button', { name: '预览未来 5 次' }));
    await waitFor(() =>
      expect(automationsApi.preview).toHaveBeenCalledWith({
        kind: 'cron',
        cron_expr: '30 9 * * *',
        timezone: 'UTC',
      }),
    );
    const list = await screen.findByLabelText('未来触发时间');
    expect(list.querySelectorAll('li')).toHaveLength(2);
    fireEvent.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() =>
      expect(automationsApi.updateTrigger).toHaveBeenCalledWith('a1', 'tr1', {
        enabled: true,
        cron_expr: '30 9 * * *',
        timezone: 'UTC',
        misfire_policy: 'skip',
      }),
    );
  });

  it('新建自动化提交多类型触发器并展示一次性 token', async () => {
    const created: AutomationCreated = {
      ...automation,
      id: 'a-new',
      name: '新任务',
      triggers: [cronTrigger, { ...apiTrigger, id: 'tr-new' }],
      trigger_tokens: { 'tr-new': 'atr_created' },
    };
    vi.mocked(automationsApi.create).mockResolvedValue(created);
    vi.mocked(automationsApi.get).mockResolvedValue(created);
    renderPage();
    await screen.findByText('每日简报');
    fireEvent.click(screen.getByRole('button', { name: '新建自动化' }));
    fireEvent.change(await screen.findByLabelText('名称'), {
      target: { value: '新任务' },
    });
    fireEvent.change(screen.getByLabelText('任务目标模板'), {
      target: { value: '生成日报' },
    });
    fireEvent.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() =>
      expect(automationsApi.create).toHaveBeenCalledWith(
        expect.objectContaining({
          name: '新任务',
          goal_template: '生成日报',
          triggers: [
            expect.objectContaining({
              kind: 'cron',
              cron_expr: '0 8 * * *',
              misfire_policy: 'skip',
            }),
          ],
        }),
      ),
    );
    expect(await screen.findByText('atr_created')).toBeTruthy();
  });

  it('编辑自动化只提交配置并可归档', async () => {
    vi.mocked(automationsApi.update).mockResolvedValue({
      ...automation,
      name: '改名',
    });
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    renderPage();
    await screen.findByText('每日简报');
    fireEvent.click(screen.getByTitle('编辑'));
    fireEvent.change(await screen.findByLabelText('名称'), {
      target: { value: '改名' },
    });
    fireEvent.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() =>
      expect(automationsApi.update).toHaveBeenCalledWith(
        'a1',
        expect.objectContaining({ name: '改名' }),
      ),
    );
    fireEvent.click(screen.getByTitle('归档'));
    await waitFor(() =>
      expect(automationsApi.archive).toHaveBeenCalledWith('a1'),
    );
  });

  it('空列表展示创建引导，功能禁用时提示开关', async () => {
    vi.mocked(automationsApi.list).mockResolvedValue({
      items: [],
      next_cursor: null,
    });
    renderPage();
    expect(await screen.findByText('还没有自动化')).toBeTruthy();

    vi.mocked(automationsApi.list).mockRejectedValue(
      new ApiError(409, 'automation.disabled', '自动化任务未启用'),
    );
    renderPage();
    expect(await screen.findByText('自动化任务未启用')).toBeTruthy();
  });
});
