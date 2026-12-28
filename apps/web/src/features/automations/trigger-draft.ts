/** 触发器草稿类型与校验/转换纯函数(供创建表单与编辑器复用)。 */
import type { TriggerInput, TriggerKind } from '@/lib/automations-api';

export type TriggerDraft = {
  kind: TriggerKind;
  enabled: boolean;
  cron_expr: string;
  timezone: string;
  run_at: string;
  event_type: string;
  event_filter: string;
  misfire_policy: 'skip' | 'fire_once';
  coalesce_window_seconds: string;
};

export const EVENT_TYPES = [
  'run.completed.v1',
  'run.failed.v1',
  'run.blocked.v1',
  'run.timeout.v1',
  'run.cancelled.v1',
];

export function emptyTrigger(kind: TriggerKind): TriggerDraft {
  const inHour = new Date(Date.now() + 3_600_000);
  inHour.setMinutes(0, 0, 0);
  const local = new Date(inHour.getTime() - inHour.getTimezoneOffset() * 60000)
    .toISOString()
    .slice(0, 16);
  return {
    kind,
    enabled: true,
    cron_expr: kind === 'cron' ? '0 8 * * *' : '',
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC',
    run_at: local,
    event_type: EVENT_TYPES[0],
    event_filter: '',
    misfire_policy: 'skip',
    coalesce_window_seconds: '0',
  };
}

export function parseTrigger(draft: TriggerDraft): TriggerInput {
  const base: TriggerInput = { kind: draft.kind, enabled: draft.enabled };
  if (draft.kind === 'cron') {
    return {
      ...base,
      cron_expr: draft.cron_expr,
      timezone: draft.timezone,
      misfire_policy: draft.misfire_policy,
    };
  }
  if (draft.kind === 'once') {
    return {
      ...base,
      run_at: new Date(draft.run_at).toISOString(),
      misfire_policy: draft.misfire_policy,
    };
  }
  if (draft.kind === 'event') {
    let filter: Record<string, unknown> = {};
    if (draft.event_filter.trim()) {
      const parsed: unknown = JSON.parse(draft.event_filter);
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        throw new Error('事件过滤必须是 JSON 对象');
      }
      filter = parsed as Record<string, unknown>;
    }
    return {
      ...base,
      event_type: draft.event_type,
      event_filter: filter,
      coalesce_window_seconds: Number(draft.coalesce_window_seconds) || 0,
    };
  }
  return base;
}

export const inputClass =
  'h-8 w-full rounded-md border border-ha-border bg-ha-panel px-2.5 text-[12px] text-ha-text outline-none focus:border-ha-accent';
