/** 单个触发器的字段渲染(创建表单与详情抽屉内联编辑共用) + cron 预览。 */
import { Input } from '@beauty/design';
import { useState } from 'react';

import { ConsoleButton } from '@/components/console/ui';
import { automationsApi } from '@/lib/automations-api';

import { formatDateTime } from './automation-display';
import { EVENT_TYPES, inputClass } from './trigger-draft';
import type { TriggerDraft } from './trigger-draft';

function CronPreview({ draft }: { draft: TriggerDraft }) {
  const [runs, setRuns] = useState<string[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const preview = async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await automationsApi.preview({
        kind: 'cron',
        cron_expr: draft.cron_expr,
        timezone: draft.timezone,
      });
      setRuns(result.next_runs);
    } catch (caught) {
      setRuns(null);
      setError(caught instanceof Error ? caught.message : '预览失败');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="space-y-1">
      <ConsoleButton
        size="sm"
        variant="secondary"
        onClick={() => void preview()}
        disabled={loading}
      >
        {loading ? '预览中…' : '预览未来 5 次'}
      </ConsoleButton>
      {error ? <p className="text-[11px] text-ha-danger">{error}</p> : null}
      {runs ? (
        runs.length > 0 ? (
          <ol
            aria-label="未来触发时间"
            className="list-decimal space-y-0.5 pl-4 text-[11px] text-ha-muted"
          >
            {runs.map((run) => (
              <li key={run}>{formatDateTime(run)}</li>
            ))}
          </ol>
        ) : (
          <p className="text-[11px] text-ha-muted">没有可预览的触发时间</p>
        )
      ) : null}
    </div>
  );
}

export function TriggerFields({
  draft,
  onChange,
}: {
  draft: TriggerDraft;
  onChange: (next: TriggerDraft) => void;
}) {
  const set = (patch: Partial<TriggerDraft>) =>
    onChange({ ...draft, ...patch });

  return (
    <>
      {draft.kind === 'cron' ? (
        <div className="space-y-2">
          <div className="grid grid-cols-2 gap-2">
            <Input
              aria-label="cron 表达式"
              placeholder="0 8 * * *"
              value={draft.cron_expr}
              onChange={(event) => set({ cron_expr: event.target.value })}
            />
            <Input
              aria-label="时区"
              placeholder="Asia/Shanghai"
              value={draft.timezone}
              onChange={(event) => set({ timezone: event.target.value })}
            />
          </div>
          <CronPreview draft={draft} />
        </div>
      ) : null}
      {draft.kind === 'once' ? (
        <Input
          aria-label="单次触发时间"
          type="datetime-local"
          value={draft.run_at}
          onChange={(event) => set({ run_at: event.target.value })}
        />
      ) : null}
      {draft.kind === 'event' ? (
        <div className="space-y-2">
          <select
            aria-label="事件类型"
            className={inputClass}
            value={draft.event_type}
            onChange={(event) => set({ event_type: event.target.value })}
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
            value={draft.event_filter}
            onChange={(event) => set({ event_filter: event.target.value })}
          />
          <Input
            aria-label="事件合流窗口(秒)"
            type="number"
            min={0}
            max={3600}
            placeholder="事件合流窗口(秒)"
            value={draft.coalesce_window_seconds}
            onChange={(event) =>
              set({ coalesce_window_seconds: event.target.value })
            }
          />
        </div>
      ) : null}
      {draft.kind === 'api' ? (
        <p className="text-[12px] text-ha-muted">
          保存后会一次性展示专属 Bearer token 与调用入口。
        </p>
      ) : null}
      {draft.kind === 'cron' || draft.kind === 'once' ? (
        <select
          aria-label="错过策略"
          className={inputClass}
          value={draft.misfire_policy}
          onChange={(event) =>
            set({
              misfire_policy: event.target.value as 'skip' | 'fire_once',
            })
          }
        >
          <option value="skip">错过:跳过</option>
          <option value="fire_once">错过:补跑一次</option>
        </select>
      ) : null}
    </>
  );
}
