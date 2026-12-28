/** 自动化创建表单的触发器编辑器(多触发器 OR):cron/单次/事件/API。 */
import { Input } from '@beauty/design';
import { Plus, Trash2 } from 'lucide-react';

import { ConsoleButton } from '@/components/console/ui';
import type { TriggerKind } from '@/lib/automations-api';

import { EVENT_TYPES, emptyTrigger, inputClass } from './trigger-draft';
import type { TriggerDraft } from './trigger-draft';

export function TriggerEditor({
  triggers,
  onChange,
}: {
  triggers: TriggerDraft[];
  onChange: (next: TriggerDraft[]) => void;
}) {
  const updateTrigger = (index: number, patch: Partial<TriggerDraft>) => {
    onChange(
      triggers.map((item, i) => (i === index ? { ...item, ...patch } : item)),
    );
  };

  return (
    <section className="space-y-2 rounded-md border border-ha-border p-3">
      <div className="flex items-center justify-between">
        <h3 className="text-[12px] font-medium text-ha-text-2">
          触发器(OR 关系)
        </h3>
        <ConsoleButton
          size="sm"
          variant="secondary"
          onClick={() => onChange([...triggers, emptyTrigger('event')])}
        >
          <Plus className="h-3.5 w-3.5" />
          添加触发器
        </ConsoleButton>
      </div>
      {triggers.map((trigger, index) => (
        <div
          key={`${trigger.kind}-${index}`}
          className="space-y-2 rounded border border-ha-border bg-ha-panel/50 p-2.5"
        >
          <div className="flex items-center gap-2">
            <select
              aria-label="触发器类型"
              className={inputClass}
              value={trigger.kind}
              onChange={(event) =>
                updateTrigger(index, {
                  kind: event.target.value as TriggerKind,
                })
              }
            >
              <option value="cron">cron</option>
              <option value="once">单次</option>
              <option value="event">事件</option>
              <option value="api">API</option>
            </select>
            <label className="flex shrink-0 items-center gap-1 text-[12px] text-ha-muted">
              <input
                type="checkbox"
                checked={trigger.enabled}
                onChange={(event) =>
                  updateTrigger(index, { enabled: event.target.checked })
                }
              />
              启用
            </label>
            <button
              type="button"
              aria-label="删除触发器"
              className="text-ha-muted hover:text-ha-danger"
              onClick={() => onChange(triggers.filter((_, i) => i !== index))}
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          </div>
          {trigger.kind === 'cron' ? (
            <div className="grid grid-cols-2 gap-2">
              <Input
                aria-label="cron 表达式"
                placeholder="0 8 * * *"
                value={trigger.cron_expr}
                onChange={(event) =>
                  updateTrigger(index, { cron_expr: event.target.value })
                }
              />
              <Input
                aria-label="时区"
                placeholder="Asia/Shanghai"
                value={trigger.timezone}
                onChange={(event) =>
                  updateTrigger(index, { timezone: event.target.value })
                }
              />
            </div>
          ) : null}
          {trigger.kind === 'once' ? (
            <Input
              aria-label="单次触发时间"
              type="datetime-local"
              value={trigger.run_at}
              onChange={(event) =>
                updateTrigger(index, { run_at: event.target.value })
              }
            />
          ) : null}
          {trigger.kind === 'event' ? (
            <div className="space-y-2">
              <select
                aria-label="事件类型"
                className={inputClass}
                value={trigger.event_type}
                onChange={(event) =>
                  updateTrigger(index, { event_type: event.target.value })
                }
              >
                {EVENT_TYPES.map((item) => (
                  <option key={item} value={item}>
                    {item}
                  </option>
                ))}
              </select>
              <Input
                aria-label="事件过滤 JSON"
                placeholder='过滤(可选 JSON): {"status": "completed"}'
                value={trigger.event_filter}
                onChange={(event) =>
                  updateTrigger(index, { event_filter: event.target.value })
                }
              />
              <Input
                aria-label="事件合流窗口(秒)"
                type="number"
                min={0}
                max={3600}
                placeholder="事件合流窗口(秒)"
                value={trigger.coalesce_window_seconds}
                onChange={(event) =>
                  updateTrigger(index, {
                    coalesce_window_seconds: event.target.value,
                  })
                }
              />
            </div>
          ) : null}
          {trigger.kind === 'api' ? (
            <p className="text-[12px] text-ha-muted">
              保存后会一次性展示专属 Bearer token 与调用入口。
            </p>
          ) : null}
          {trigger.kind === 'cron' || trigger.kind === 'once' ? (
            <select
              aria-label="错过策略"
              className={inputClass}
              value={trigger.misfire_policy}
              onChange={(event) =>
                updateTrigger(index, {
                  misfire_policy: event.target.value as 'skip' | 'fire_once',
                })
              }
            >
              <option value="skip">错过:跳过</option>
              <option value="fire_once">错过:补跑一次</option>
            </select>
          ) : null}
        </div>
      ))}
    </section>
  );
}
