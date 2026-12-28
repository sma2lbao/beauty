/** 自动化创建表单的触发器编辑器(多触发器 OR):cron/单次/事件/API。 */
import { Plus, Trash2 } from 'lucide-react';

import { ConsoleButton } from '@/components/console/ui';
import type { TriggerKind } from '@/lib/automations-api';

import { TriggerFields } from './trigger-fields';
import { emptyTrigger, inputClass } from './trigger-draft';
import type { TriggerDraft } from './trigger-draft';

export function TriggerEditor({
  triggers,
  onChange,
}: {
  triggers: TriggerDraft[];
  onChange: (next: TriggerDraft[]) => void;
}) {
  const updateTrigger = (index: number, next: TriggerDraft) => {
    onChange(triggers.map((item, i) => (i === index ? next : item)));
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
                onChange(
                  triggers.map((item, i) =>
                    i === index
                      ? emptyTrigger(event.target.value as TriggerKind)
                      : item,
                  ),
                )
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
                  updateTrigger(index, {
                    ...trigger,
                    enabled: event.target.checked,
                  })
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
          <TriggerFields
            draft={trigger}
            onChange={(next) => updateTrigger(index, next)}
          />
        </div>
      ))}
    </section>
  );
}
