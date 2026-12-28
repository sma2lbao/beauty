/** 自动化列表:触发摘要、状态、下次时间与快捷操作。 */
import { Pause, Pencil, Play, Plus, Trash2 } from 'lucide-react';

import {
  ConsoleButton,
  ConsolePanel,
  EmptyPanel,
  ToneBadge,
} from '@/components/console/ui';

import {
  AUTOMATION_STATUS_LABELS,
  PAUSE_REASON_LABELS,
  automationStatusTone,
  formatRelative,
  triggerSummary,
} from './automation-display';
import type { AutomationsModel } from './use-automations-model';

export function AutomationList({ model }: { model: AutomationsModel }) {
  if (model.disabled) {
    return (
      <EmptyPanel
        title="自动化任务未启用"
        description="服务端总开关 AUTOMATIONS_ENABLED=false;启用并重启 orchestrator 后即可使用。"
      />
    );
  }
  if (model.listQuery.isLoading) {
    return <p className="text-[12px] text-ha-muted">加载中…</p>;
  }
  if (model.listQuery.isError) {
    return (
      <p role="alert" className="text-[12px] text-ha-danger">
        列表加载失败:{model.listQuery.error.message}
      </p>
    );
  }
  if (model.items.length === 0) {
    return (
      <EmptyPanel
        title="还没有自动化"
        description="创建第一条:设定 cron/单次/事件/API 触发器,到点或收到事件后自动创建任务。"
        action={
          <ConsoleButton variant="primary" size="sm" onClick={model.openCreate}>
            <Plus className="h-3.5 w-3.5" />
            新建自动化
          </ConsoleButton>
        }
      />
    );
  }
  return (
    <ul className="space-y-2">
      {model.items.map((automation) => {
        const active = automation.id === model.selectedId;
        const latest = automation.latest_occurrence;
        return (
          <li key={automation.id}>
            <ConsolePanel
              className={
                active
                  ? 'border-ha-accent/60 bg-ha-panel-2/60 px-3 py-2.5'
                  : 'px-3 py-2.5 hover:border-ha-border-strong'
              }
            >
              <div className="flex flex-wrap items-start gap-3">
                <button
                  type="button"
                  className="min-w-0 flex-1 text-left"
                  onClick={() => model.setSelectedId(automation.id)}
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="truncate text-[13px] font-medium text-ha-text">
                      {automation.name}
                    </span>
                    <ToneBadge tone={automationStatusTone(automation)}>
                      {AUTOMATION_STATUS_LABELS[automation.status] ??
                        automation.status}
                    </ToneBadge>
                    {automation.paused_reason ? (
                      <span className="text-[11px] text-ha-muted">
                        {PAUSE_REASON_LABELS[automation.paused_reason] ??
                          automation.paused_reason}
                      </span>
                    ) : null}
                    <span className="text-[11px] text-ha-muted">
                      {automation.triggers.length} 个触发器
                    </span>
                  </div>
                  <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-ha-muted">
                    <span>
                      {automation.triggers[0]
                        ? triggerSummary(automation.triggers[0])
                        : '无触发器'}
                      {automation.triggers.length > 1
                        ? ` +${automation.triggers.length - 1}`
                        : ''}
                    </span>
                    <span>
                      下次:
                      {automation.next_run_at
                        ? formatRelative(automation.next_run_at)
                        : '—'}
                    </span>
                    <span>
                      最近:
                      {latest
                        ? `${latest.status}${latest.error_code ? ` (${latest.error_code})` : ''}`
                        : '—'}
                    </span>
                    <span>连续失败:{automation.consecutive_failures}</span>
                  </div>
                </button>
                <div className="flex shrink-0 items-center gap-1">
                  {automation.status === 'active' ? (
                    <ConsoleButton
                      size="sm"
                      variant="secondary"
                      title="立即运行"
                      disabled={model.runNowMutation.isPending}
                      onClick={() => model.runNowMutation.mutate(automation.id)}
                    >
                      <Play className="h-3.5 w-3.5" />
                    </ConsoleButton>
                  ) : null}
                  {automation.status === 'active' ? (
                    <ConsoleButton
                      size="sm"
                      variant="secondary"
                      title="暂停"
                      disabled={model.pauseMutation.isPending}
                      onClick={() => model.pauseMutation.mutate(automation.id)}
                    >
                      <Pause className="h-3.5 w-3.5" />
                    </ConsoleButton>
                  ) : null}
                  {automation.status === 'paused' ? (
                    <ConsoleButton
                      size="sm"
                      variant="secondary"
                      title="恢复"
                      disabled={model.resumeMutation.isPending}
                      onClick={() => model.resumeMutation.mutate(automation.id)}
                    >
                      <Play className="h-3.5 w-3.5" />
                    </ConsoleButton>
                  ) : null}
                  <ConsoleButton
                    size="sm"
                    variant="secondary"
                    title="编辑"
                    onClick={() => model.openEdit(automation)}
                  >
                    <Pencil className="h-3.5 w-3.5" />
                  </ConsoleButton>
                  <ConsoleButton
                    size="sm"
                    variant="secondary"
                    title="归档"
                    disabled={model.archiveMutation.isPending}
                    onClick={() => {
                      if (window.confirm(`归档自动化「${automation.name}」?`)) {
                        model.archiveMutation.mutate(automation.id);
                      }
                    }}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </ConsoleButton>
                </div>
              </div>
            </ConsolePanel>
          </li>
        );
      })}
    </ul>
  );
}
