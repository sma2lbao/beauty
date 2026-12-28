/**
 * 自动化任务 API 客户端(P0-2,docs/contracts/automations.md §9)。
 * 统一错误契约与鉴权头由 @/lib/http 提供;默认同源走 API 网关。
 */
import { runsBase as BASE } from '@/config/env';
import { ApiError, createHttpClient, isUnauthorized } from '@/lib/http';

export { ApiError, isUnauthorized };

export type TriggerKind = 'cron' | 'once' | 'event' | 'api';
export type AutomationStatus = 'active' | 'paused' | 'done';
export type OccurrenceStatus =
  | 'pending'
  | 'queued'
  | 'running'
  | 'succeeded'
  | 'failed'
  | 'skipped'
  | 'cancelled';

export type AutomationTrigger = {
  id: string;
  automation_id: string;
  kind: TriggerKind;
  enabled: boolean;
  cron_expr: string | null;
  timezone: string | null;
  run_at: string | null;
  event_type: string | null;
  event_filter: Record<string, unknown>;
  misfire_policy: string;
  coalesce_window_seconds: number;
  token_prefix: string | null;
  has_token: boolean;
  next_run_at: string | null;
  token_last_used_at: string | null;
  created_at: string;
  updated_at: string;
};

export type AutomationTriggerSecret = AutomationTrigger & {
  token?: string | null;
};

export type Automation = {
  id: string;
  name: string;
  description: string;
  status: AutomationStatus;
  paused_reason: string | null;
  title_template: string;
  goal_template: string;
  triggers: AutomationTrigger[];
  skill_id: string | null;
  model: string | null;
  workspace_id: string | null;
  repo_ref: Record<string, unknown> | null;
  mcp_server_ids: string[];
  connector_providers: string[];
  timeout_seconds: number | null;
  token_budget: number;
  cost_budget_usd: number | null;
  max_concurrent_runs: number;
  max_queue_depth: number;
  overflow_policy: 'skip' | 'queue';
  rate_limit_max_invocations: number;
  rate_limit_window_seconds: number;
  auto_approve_plan: boolean;
  notify_channels: string[];
  consecutive_failures: number;
  backoff_until: string | null;
  next_run_at: string | null;
  last_triggered_at: string | null;
  latest_occurrence: AutomationOccurrence | null;
  created_at: string;
  updated_at: string;
};

export type AutomationOccurrence = {
  id: string;
  automation_id: string;
  trigger_id: string | null;
  trigger_source: string;
  scheduled_for: string | null;
  title: string;
  goal: string;
  status: OccurrenceStatus;
  run_id: string | null;
  depth: number;
  attempts: number;
  error_code: string | null;
  error_message: string | null;
  queued_at: string | null;
  dispatched_at: string | null;
  finished_at: string | null;
  created_at: string;
};

export type AutomationPage = {
  items: Automation[];
  next_cursor: string | null;
};

export type OccurrencePage = {
  items: AutomationOccurrence[];
  next_cursor: string | null;
};

export type TriggerInput = {
  kind: TriggerKind;
  enabled?: boolean;
  cron_expr?: string | null;
  timezone?: string | null;
  run_at?: string | null;
  event_type?: string | null;
  event_filter?: Record<string, unknown>;
  misfire_policy?: 'skip' | 'fire_once';
  coalesce_window_seconds?: number;
};

export type TriggerPatch = Partial<Omit<TriggerInput, 'kind'>>;

export type AutomationInput = {
  name: string;
  description?: string;
  title_template: string;
  goal_template: string;
  triggers?: TriggerInput[];
  skill_id?: string | null;
  model?: string | null;
  workspace_id?: string | null;
  timeout_seconds?: number | null;
  token_budget?: number | null;
  cost_budget_usd?: number | null;
  max_concurrent_runs?: number | null;
  max_queue_depth?: number;
  overflow_policy?: 'skip' | 'queue';
  rate_limit_max_invocations?: number | null;
  rate_limit_window_seconds?: number | null;
  auto_approve_plan?: boolean;
  notify_channels?: string[];
};

export type AutomationPatch = Partial<Omit<AutomationInput, 'triggers'>>;

export type AutomationCreated = Automation & {
  trigger_tokens: Record<string, string>;
};

export type PreviewInput = {
  kind?: TriggerKind;
  cron_expr?: string | null;
  timezone?: string | null;
  run_at?: string | null;
};

const http = createHttpClient(BASE);

export const automationsApi = {
  list: (params: { limit?: number; cursor?: string; status?: string } = {}) => {
    const search = new URLSearchParams();
    search.set('limit', String(params.limit ?? 50));
    if (params.cursor) search.set('cursor', params.cursor);
    if (params.status) search.set('status', params.status);
    return http.request<AutomationPage>(`/api/v1/automations?${search}`);
  },
  get: (automationId: string) =>
    http.request<Automation>(`/api/v1/automations/${automationId}`),
  create: (body: AutomationInput) =>
    http.request<AutomationCreated>('/api/v1/automations', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  update: (automationId: string, body: AutomationPatch) =>
    http.request<Automation>(`/api/v1/automations/${automationId}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  archive: (automationId: string) =>
    http.request<void>(`/api/v1/automations/${automationId}`, {
      method: 'DELETE',
    }),
  pause: (automationId: string) =>
    http.request<Automation>(`/api/v1/automations/${automationId}/pause`, {
      method: 'POST',
    }),
  resume: (automationId: string) =>
    http.request<Automation>(`/api/v1/automations/${automationId}/resume`, {
      method: 'POST',
    }),
  runNow: (automationId: string) =>
    http.request<{ occurrence_id: string; status: string }>(
      `/api/v1/automations/${automationId}/run`,
      { method: 'POST' },
    ),
  addTrigger: (automationId: string, body: TriggerInput) =>
    http.request<AutomationTriggerSecret>(
      `/api/v1/automations/${automationId}/triggers`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  updateTrigger: (
    automationId: string,
    triggerId: string,
    body: TriggerPatch,
  ) =>
    http.request<AutomationTrigger>(
      `/api/v1/automations/${automationId}/triggers/${triggerId}`,
      { method: 'PATCH', body: JSON.stringify(body) },
    ),
  deleteTrigger: (automationId: string, triggerId: string) =>
    http.request<void>(
      `/api/v1/automations/${automationId}/triggers/${triggerId}`,
      { method: 'DELETE' },
    ),
  rotateToken: (automationId: string, triggerId: string) =>
    http.request<AutomationTriggerSecret>(
      `/api/v1/automations/${automationId}/triggers/${triggerId}/rotate-token`,
      { method: 'POST' },
    ),
  occurrences: (
    automationId: string,
    params: { limit?: number; cursor?: string } = {},
  ) => {
    const search = new URLSearchParams();
    search.set('limit', String(params.limit ?? 50));
    if (params.cursor) search.set('cursor', params.cursor);
    return http.request<OccurrencePage>(
      `/api/v1/automations/${automationId}/occurrences?${search}`,
    );
  },
  preview: (body: PreviewInput) =>
    http.request<{ next_runs: string[] }>('/api/v1/automations/preview', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
};
