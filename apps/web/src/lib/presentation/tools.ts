/**
 * 工具调用展示:从 run 事件/对话历史提取,并把参数 JSON 压成一行摘要。
 */
import type { MessageToolCall } from '@/lib/conversations-api';
import { toolCallMetaFrom, type ToolCallMeta } from '@/lib/tool-meta';
import type { RunEvent } from '@/lib/runs-api';

import { asText } from './format';

export type { ToolCallMeta, ToolDecision, ToolRisk } from '@/lib/tool-meta';

/**
 * 工具调用展示对象:核心字段来自 run.tool.called.v1,P1 起后端还可能补
 * risk/decision/error_code/duration_ms/paths/sha256 等富字段(全部可缺省)。
 */
export type ToolCall = {
  seq: number;
  name: string;
  arguments: string;
  ok: boolean;
  detail: string;
  occurredAt?: string;
} & ToolCallMeta;

export function toolCallsFrom(events: readonly RunEvent[]): ToolCall[] {
  return events
    .filter((event) => event.type === 'run.tool.called.v1')
    .map((event) => ({
      seq: event.seq,
      name: asText(event.payload.name, 'tool'),
      arguments: asText(event.payload.arguments),
      ok: event.payload.ok !== false,
      detail: asText(event.payload.detail),
      occurredAt: event.occurred_at,
      ...toolCallMetaFrom(event.payload),
    }));
}

/**
 * 对话历史里的过程项 → 展示对象。
 *
 * 对话路径把每轮工具调用随 assistant 消息落库(与 run.tool.called.v1 同形),
 * 刷新后复用同一张 ToolCallCard;decide 只认 auto/approved(其余是未执行)。
 */
export function toolCallsFromMessage(
  calls: readonly MessageToolCall[] | undefined,
): ToolCall[] {
  return (calls ?? []).map((call, index) => ({
    seq: index,
    name: call.name,
    arguments: call.arguments,
    ok: call.ok !== false,
    detail: call.detail ?? '',
    risk: call.risk,
    decision:
      call.decision === 'approved'
        ? 'approved'
        : call.decision === 'auto'
          ? 'auto'
          : undefined,
    errorCode: call.error_code ?? undefined,
    durationMs: call.duration_ms,
    resultChars: call.result_chars,
    truncated: call.truncated,
    confirmationId: call.confirmation_id,
    confirmationExpiresAt: call.expires_at,
  }));
}

/** 从工具参数 JSON 里提炼一行摘要(read_file 的路径、对外发布的目标…)。 */
export function summarizeArguments(argumentsText: string): string {
  try {
    const parsed = JSON.parse(argumentsText || '{}') as unknown;
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      const entries = Object.entries(parsed as Record<string, unknown>);
      if (entries.length === 0) return '';
      return entries
        .slice(0, 2)
        .map(([key, value]) => {
          const text =
            typeof value === 'string' ? value : (JSON.stringify(value) ?? '');
          const short = text.length > 48 ? `${text.slice(0, 48)}…` : text;
          return `${key}=${short}`;
        })
        .join(' · ');
    }
    return String(parsed);
  } catch {
    return argumentsText.length > 64
      ? `${argumentsText.slice(0, 64)}…`
      : argumentsText;
  }
}
