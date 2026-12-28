/** 自动化展示层的标签/时间格式化(纯函数,便于测试与复用)。 */
import type { Tone } from '@beauty/design';

import type {
  Automation,
  AutomationOccurrence,
  AutomationTrigger,
  TriggerKind,
} from '@/lib/automations-api';

export const TRIGGER_KIND_LABELS: Record<TriggerKind, string> = {
  cron: '定时',
  once: '单次',
  event: '事件',
  api: 'API',
};

export const OCCURRENCE_STATUS_LABELS: Record<string, string> = {
  pending: '待执行',
  queued: '排队中',
  running: '执行中',
  succeeded: '已完成',
  failed: '失败',
  skipped: '已跳过',
  cancelled: '已取消',
};

export const OCCURRENCE_STATUS_TONES: Record<string, Tone> = {
  pending: 'neutral',
  queued: 'info',
  running: 'accent',
  succeeded: 'success',
  failed: 'danger',
  skipped: 'warning',
  cancelled: 'neutral',
};

export const AUTOMATION_STATUS_LABELS: Record<string, string> = {
  active: '运行中',
  paused: '已暂停',
  done: '已完成',
};

export const PAUSE_REASON_LABELS: Record<string, string> = {
  user: '手动暂停',
  failures: '连续失败',
  needs_attention: '等待人工处理',
  quota: '配额不足',
};

export function automationStatusTone(automation: Automation): Tone {
  if (automation.status === 'active') return 'success';
  if (automation.status === 'paused') return 'warning';
  return 'neutral';
}

export function triggerSummary(trigger: AutomationTrigger): string {
  if (trigger.kind === 'cron') {
    return `${trigger.cron_expr ?? ''} (${trigger.timezone ?? 'UTC'})`;
  }
  if (trigger.kind === 'once') {
    return trigger.run_at ? formatDateTime(trigger.run_at) : '单次';
  }
  if (trigger.kind === 'event') {
    const keys = Object.keys(trigger.event_filter ?? {});
    return keys.length > 0
      ? `${trigger.event_type ?? ''} · 过滤 ${keys.length} 项`
      : (trigger.event_type ?? '事件');
  }
  return trigger.has_token
    ? `Token ${trigger.token_prefix ?? ''}…`
    : 'API 触发器';
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function formatRelative(value: string | null | undefined): string {
  if (!value) return '—';
  const diff = new Date(value).getTime() - Date.now();
  if (Number.isNaN(diff)) return value;
  const abs = Math.abs(diff);
  const minutes = Math.round(abs / 60000);
  const label =
    minutes < 1
      ? '不到 1 分钟'
      : minutes < 60
        ? `${minutes} 分钟`
        : minutes < 1440
          ? `${Math.round(minutes / 60)} 小时`
          : `${Math.round(minutes / 1440)} 天`;
  return diff >= 0 ? `${label}后` : `${label}前`;
}

export function latestFailure(occurrence: AutomationOccurrence | null): string {
  if (!occurrence?.error_message && !occurrence?.error_code) return '—';
  return occurrence.error_message ?? occurrence.error_code ?? '—';
}
