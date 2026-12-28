import { describe, expect, it } from 'vitest';

import type {
  Automation,
  AutomationOccurrence,
  AutomationTrigger,
} from '@/lib/automations-api';

import {
  automationStatusTone,
  formatDateTime,
  formatRelative,
  latestFailure,
  triggerSummary,
} from './automation-display';

const trigger: AutomationTrigger = {
  id: 't1',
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
  next_run_at: null,
  token_last_used_at: null,
  created_at: '2026-12-27T00:00:00+00:00',
  updated_at: '2026-12-27T00:00:00+00:00',
};

const occurrence: AutomationOccurrence = {
  id: 'o1',
  automation_id: 'a1',
  trigger_id: 't1',
  trigger_source: 'event',
  scheduled_for: null,
  title: '自动',
  goal: '跑',
  status: 'failed',
  run_id: 'r1',
  depth: 0,
  attempts: 1,
  error_code: 'run.failed',
  error_message: 'boom',
  queued_at: null,
  dispatched_at: null,
  finished_at: null,
  created_at: '2026-12-27T00:00:00+00:00',
};

describe('automation-display', () => {
  it('格式化各类触发器摘要', () => {
    expect(triggerSummary(trigger)).toBe('0 8 * * * (Asia/Shanghai)');
    expect(
      triggerSummary({
        ...trigger,
        kind: 'once',
        run_at: '2026-12-28T00:00:00+00:00',
        cron_expr: null,
        timezone: null,
      }),
    ).not.toBe('—');
    expect(
      triggerSummary({
        ...trigger,
        kind: 'event',
        event_type: 'run.completed.v1',
        event_filter: { status: 'completed' },
      }),
    ).toBe('run.completed.v1 · 过滤 1 项');
    expect(
      triggerSummary({
        ...trigger,
        kind: 'event',
        event_type: 'run.failed.v1',
        event_filter: {},
      }),
    ).toBe('run.failed.v1');
    expect(
      triggerSummary({
        ...trigger,
        kind: 'api',
        has_token: true,
        token_prefix: 'atr_abc',
      }),
    ).toBe('Token atr_abc…');
    expect(triggerSummary({ ...trigger, kind: 'api', has_token: false })).toBe(
      'API 触发器',
    );
  });

  it('时间/状态/失败摘要处理边界值', () => {
    expect(formatDateTime(null)).toBe('—');
    expect(formatDateTime('not-a-date')).toBe('not-a-date');
    expect(formatDateTime('2026-12-27T00:00:00+00:00')).not.toBe('—');
    expect(formatRelative(null)).toBe('—');
    expect(formatRelative('bad')).toBe('bad');
    const future = new Date(Date.now() + 10 * 60 * 1000).toISOString();
    const past = new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString();
    expect(formatRelative(future)).toContain('后');
    expect(formatRelative(past)).toContain('前');
    expect(formatRelative(new Date().toISOString())).toContain('1 分钟');
    expect(latestFailure(null)).toBe('—');
    expect(latestFailure(occurrence)).toBe('boom');
    expect(latestFailure({ ...occurrence, error_message: null })).toBe(
      'run.failed',
    );
  });

  it('按状态映射 tone', () => {
    const base = {
      id: 'a1',
      status: 'active',
    } as Automation;
    expect(automationStatusTone(base)).toBe('success');
    expect(automationStatusTone({ ...base, status: 'paused' })).toBe('warning');
    expect(automationStatusTone({ ...base, status: 'done' })).toBe('neutral');
  });
});
