/** 详情抽屉里的单个触发器内联编辑/新增面板(字段校验 + cron 预览)。 */
import { useState } from 'react';

import { ConsoleButton } from '@/components/console/ui';
import type {
  TriggerInput,
  TriggerKind,
  TriggerPatch,
} from '@/lib/automations-api';

import { TRIGGER_KIND_LABELS } from './automation-display';
import { TriggerFields } from './trigger-fields';
import {
  emptyTrigger,
  inputClass,
  parseTrigger,
  triggerPatchFromDraft,
} from './trigger-draft';
import type { TriggerDraft } from './trigger-draft';

type PanelBase = {
  initial: TriggerDraft;
  pending: boolean;
  onCancel: () => void;
};

type PanelProps =
  | (PanelBase & {
      mode: 'create';
      onSubmit: (payload: TriggerInput) => Promise<unknown>;
    })
  | (PanelBase & {
      mode: 'edit';
      onSubmit: (payload: TriggerPatch) => Promise<unknown>;
    });

export function TriggerEditPanel(props: PanelProps) {
  const { initial, pending, onCancel } = props;
  const [draft, setDraft] = useState<TriggerDraft>(initial);
  const [error, setError] = useState<string | null>(null);

  const changeKind = (kind: TriggerKind) => {
    setDraft({ ...emptyTrigger(kind), enabled: draft.enabled });
  };

  const submit = async () => {
    setError(null);
    try {
      if (props.mode === 'create') {
        await props.onSubmit(parseTrigger(draft));
      } else {
        await props.onSubmit(triggerPatchFromDraft(draft));
      }
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '保存失败');
    }
  };

  return (
    <div className="space-y-2 rounded border border-ha-border bg-ha-panel/70 p-2.5">
      <div className="flex items-center gap-2">
        {props.mode === 'create' ? (
          <select
            aria-label="触发器类型"
            className={inputClass}
            value={draft.kind}
            onChange={(event) => changeKind(event.target.value as TriggerKind)}
          >
            <option value="cron">cron</option>
            <option value="once">单次</option>
            <option value="event">事件</option>
            <option value="api">API</option>
          </select>
        ) : (
          <span className="text-[12px] text-ha-text-2">
            {TRIGGER_KIND_LABELS[draft.kind]}触发器
          </span>
        )}
        <label className="flex shrink-0 items-center gap-1 text-[12px] text-ha-muted">
          <input
            type="checkbox"
            checked={draft.enabled}
            onChange={(event) =>
              setDraft({ ...draft, enabled: event.target.checked })
            }
          />
          启用
        </label>
      </div>
      <TriggerFields draft={draft} onChange={setDraft} />
      {error ? (
        <p role="alert" className="text-[12px] text-ha-danger">
          {error}
        </p>
      ) : null}
      <div className="flex items-center gap-1.5">
        <ConsoleButton
          size="sm"
          variant="primary"
          disabled={pending}
          onClick={() => void submit()}
        >
          {pending ? '保存中…' : '保存'}
        </ConsoleButton>
        <ConsoleButton size="sm" variant="secondary" onClick={onCancel}>
          取消
        </ConsoleButton>
      </div>
    </div>
  );
}
