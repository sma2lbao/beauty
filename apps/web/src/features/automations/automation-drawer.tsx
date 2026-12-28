/** 自动化详情抽屉:触发器管理、一次性 token、触发记录时间线。 */
import { Alert } from '@beauty/design';
import { KeyRound, Pencil, Plus, RefreshCw, Trash2, X } from 'lucide-react';
import { useState } from 'react';
import { Link } from 'react-router';

import { ConsoleButton, ToneBadge } from '@/components/console/ui';
import type { TriggerKind } from '@/lib/automations-api';

import {
  OCCURRENCE_STATUS_LABELS,
  OCCURRENCE_STATUS_TONES,
  PAUSE_REASON_LABELS,
  TRIGGER_KIND_LABELS,
  formatDateTime,
  formatRelative,
  triggerSummary,
} from './automation-display';
import { TriggerEditPanel } from './trigger-edit-panel';
import { draftFromTrigger, emptyTrigger } from './trigger-draft';
import type { AutomationsModel } from './use-automations-model';

export function AutomationDrawer({ model }: { model: AutomationsModel }) {
  const automation = model.selectedAutomation;
  const [newKind, setNewKind] = useState<TriggerKind>('api');
  const [editingTriggerId, setEditingTriggerId] = useState<string | null>(null);
  const [addingTrigger, setAddingTrigger] = useState(false);
  if (!automation) return null;
  const token = model.oneTimeToken;

  return (
    <aside className="flex h-full w-full max-w-[560px] flex-col overflow-y-auto border-l border-ha-border bg-ha-sidebar p-4">
      <header className="flex items-start justify-between gap-3">
        <div>
          <h2 className="text-[14px] font-medium text-ha-text">
            {automation.name}
          </h2>
          <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-ha-muted">
            <ToneBadge
              tone={automation.status === 'active' ? 'success' : 'warning'}
            >
              {automation.status}
            </ToneBadge>
            {automation.paused_reason ? (
              <span>
                {PAUSE_REASON_LABELS[automation.paused_reason] ??
                  automation.paused_reason}
              </span>
            ) : null}
            <span>下次:{formatRelative(automation.next_run_at)}</span>
            <span>连续失败:{automation.consecutive_failures}</span>
          </div>
        </div>
        <button
          type="button"
          aria-label="关闭详情"
          className="text-ha-muted hover:text-ha-text"
          onClick={() => model.setSelectedId(null)}
        >
          <X className="h-4 w-4" />
        </button>
      </header>

      <div className="mt-3 flex flex-wrap gap-1.5">
        <ConsoleButton size="sm" onClick={() => model.openEdit(automation)}>
          编辑
        </ConsoleButton>
        {automation.status === 'active' ? (
          <ConsoleButton
            size="sm"
            disabled={model.pauseMutation.isPending}
            onClick={() => model.pauseMutation.mutate(automation.id)}
          >
            暂停
          </ConsoleButton>
        ) : null}
        {automation.status === 'paused' ? (
          <ConsoleButton
            size="sm"
            disabled={model.resumeMutation.isPending}
            onClick={() => model.resumeMutation.mutate(automation.id)}
          >
            恢复
          </ConsoleButton>
        ) : null}
        {automation.status === 'active' ? (
          <ConsoleButton
            size="sm"
            disabled={model.runNowMutation.isPending}
            onClick={() => model.runNowMutation.mutate(automation.id)}
          >
            立即运行
          </ConsoleButton>
        ) : null}
      </div>

      {token ? (
        <Alert variant="info" className="mt-3">
          <span className="block text-[12px] font-medium">
            API 触发器 Token(只显示一次,请立即保存)
          </span>
          <code className="mt-1 block break-all rounded bg-ha-panel px-2 py-1 text-[11px]">
            {token.token}
          </code>
          <span className="mt-1 block text-[11px] text-ha-muted">
            POST /api/v1/automation-triggers/{token.triggerId}/fire ·
            Authorization: Bearer &lt;token&gt; · Idempotency-Key 必填
          </span>
          <button
            type="button"
            className="mt-1 text-[11px] underline"
            onClick={model.dismissToken}
          >
            我已保存,关闭
          </button>
        </Alert>
      ) : null}

      <section className="mt-4">
        <h3 className="text-[12px] font-medium text-ha-text-2">触发器</h3>
        <ul className="mt-2 space-y-2">
          {automation.triggers.map((trigger) => (
            <li
              key={trigger.id}
              className="rounded-md border border-ha-border bg-ha-panel/50 px-2.5 py-2"
            >
              {editingTriggerId === trigger.id ? (
                <TriggerEditPanel
                  initial={draftFromTrigger(trigger)}
                  mode="edit"
                  pending={model.updateTriggerMutation.isPending}
                  onCancel={() => setEditingTriggerId(null)}
                  onSubmit={async (body) => {
                    await model.updateTriggerMutation.mutateAsync({
                      id: automation.id,
                      triggerId: trigger.id,
                      body,
                    });
                    setEditingTriggerId(null);
                  }}
                />
              ) : (
                <>
                  <div className="flex items-center gap-2">
                    <label className="flex items-center gap-1 text-[11px] text-ha-muted">
                      <input
                        type="checkbox"
                        checked={trigger.enabled}
                        disabled={model.updateTriggerMutation.isPending}
                        onChange={(event) =>
                          model.updateTriggerMutation.mutate({
                            id: automation.id,
                            triggerId: trigger.id,
                            body: { enabled: event.target.checked },
                          })
                        }
                      />
                      启用
                    </label>
                    <ToneBadge tone="neutral">
                      {TRIGGER_KIND_LABELS[trigger.kind]}
                    </ToneBadge>
                    <span className="min-w-0 flex-1 truncate text-[12px] text-ha-text-2">
                      {triggerSummary(trigger)}
                    </span>
                    <button
                      type="button"
                      title="编辑触发器"
                      className="text-ha-muted hover:text-ha-text"
                      onClick={() => {
                        setEditingTriggerId(trigger.id);
                        setAddingTrigger(false);
                      }}
                    >
                      <Pencil className="h-3.5 w-3.5" />
                    </button>
                    {trigger.kind === 'api' ? (
                      <button
                        type="button"
                        title="轮换 token"
                        className="text-ha-muted hover:text-ha-text"
                        disabled={model.rotateTokenMutation.isPending}
                        onClick={() =>
                          model.rotateTokenMutation.mutate({
                            id: automation.id,
                            triggerId: trigger.id,
                          })
                        }
                      >
                        <KeyRound className="h-3.5 w-3.5" />
                      </button>
                    ) : null}
                    <button
                      type="button"
                      title="删除触发器"
                      className="text-ha-muted hover:text-ha-danger"
                      onClick={() =>
                        model.deleteTriggerMutation.mutate({
                          id: automation.id,
                          triggerId: trigger.id,
                        })
                      }
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                  <p className="mt-1 text-[11px] text-ha-muted">
                    下次:{formatDateTime(trigger.next_run_at)}
                  </p>
                </>
              )}
            </li>
          ))}
        </ul>
        {addingTrigger ? (
          <div className="mt-2">
            <TriggerEditPanel
              initial={emptyTrigger(newKind)}
              mode="create"
              pending={model.addTriggerMutation.isPending}
              onCancel={() => setAddingTrigger(false)}
              onSubmit={async (body) => {
                await model.addTriggerMutation.mutateAsync({
                  id: automation.id,
                  body,
                });
                setAddingTrigger(false);
              }}
            />
          </div>
        ) : (
          <div className="mt-2 flex items-center gap-2">
            <select
              aria-label="新增触发器类型"
              className="h-8 rounded-md border border-ha-border bg-ha-panel px-2 text-[12px] text-ha-text"
              value={newKind}
              onChange={(event) =>
                setNewKind(event.target.value as TriggerKind)
              }
            >
              <option value="api">API</option>
              <option value="cron">定时</option>
              <option value="once">单次</option>
              <option value="event">事件</option>
            </select>
            <ConsoleButton
              size="sm"
              disabled={model.addTriggerMutation.isPending}
              onClick={() => setAddingTrigger(true)}
            >
              <Plus className="h-3.5 w-3.5" />
              添加触发器
            </ConsoleButton>
          </div>
        )}
      </section>

      <section className="mt-4">
        <div className="flex items-center justify-between">
          <h3 className="text-[12px] font-medium text-ha-text-2">触发记录</h3>
          <button
            type="button"
            title="刷新"
            className="text-ha-muted hover:text-ha-text"
            onClick={() => void model.occurrencesQuery.refetch()}
          >
            <RefreshCw className="h-3.5 w-3.5" />
          </button>
        </div>
        {model.occurrences.length === 0 ? (
          <p className="mt-2 text-[12px] text-ha-muted">暂无触发记录</p>
        ) : (
          <ul className="mt-2 space-y-2">
            {model.occurrences.map((occurrence) => (
              <li
                key={occurrence.id}
                className="rounded-md border border-ha-border bg-ha-panel/40 px-2.5 py-2 text-[11px]"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <ToneBadge
                    tone={
                      OCCURRENCE_STATUS_TONES[occurrence.status] ?? 'neutral'
                    }
                  >
                    {OCCURRENCE_STATUS_LABELS[occurrence.status] ??
                      occurrence.status}
                  </ToneBadge>
                  <span className="text-ha-muted">
                    {TRIGGER_KIND_LABELS[
                      occurrence.trigger_source as TriggerKind
                    ] ?? occurrence.trigger_source}
                  </span>
                  <span className="text-ha-muted">
                    {formatDateTime(occurrence.created_at)}
                  </span>
                  {occurrence.run_id ? (
                    <Link
                      className="underline"
                      to={`/runs?run=${occurrence.run_id}`}
                    >
                      查看 run
                    </Link>
                  ) : null}
                </div>
                <p className="mt-1 truncate text-ha-text-2">
                  {occurrence.title}
                </p>
                {occurrence.error_code ? (
                  <p className="mt-1 text-ha-danger">
                    {occurrence.error_code}
                    {occurrence.error_message
                      ? ` · ${occurrence.error_message}`
                      : ''}
                  </p>
                ) : null}
              </li>
            ))}
          </ul>
        )}
        {model.occurrencesQuery.hasNextPage ? (
          <ConsoleButton
            size="sm"
            className="mt-2"
            disabled={model.occurrencesQuery.isFetchingNextPage}
            onClick={() => void model.occurrencesQuery.fetchNextPage()}
          >
            {model.occurrencesQuery.isFetchingNextPage ? '加载中…' : '加载更多'}
          </ConsoleButton>
        ) : null}
      </section>
    </aside>
  );
}
