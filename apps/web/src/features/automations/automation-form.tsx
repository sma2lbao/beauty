/**
 * 新建/编辑自动化弹窗:任务模板、执行策略与多触发器编辑器(OR)。
 * 编辑模式只改任务配置,触发器在详情抽屉里管理。
 */
import { Dialog, Field, Input, Textarea } from '@beauty/design';
import { useState } from 'react';

import { ConsoleButton } from '@/components/console/ui';
import type { AutomationInput, AutomationPatch } from '@/lib/automations-api';

import { TriggerEditor } from './trigger-editor';
import { emptyTrigger, inputClass, parseTrigger } from './trigger-draft';
import type { TriggerDraft } from './trigger-draft';
import type { AutomationsModel } from './use-automations-model';

function numberOrUndefined(value: string): number | undefined {
  const trimmed = value.trim();
  if (!trimmed) return undefined;
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) ? parsed : undefined;
}

export function AutomationForm({ model }: { model: AutomationsModel }) {
  if (!model.formOpen) return null;
  return <AutomationFormBody key={model.editing?.id ?? 'new'} model={model} />;
}

function AutomationFormBody({ model }: { model: AutomationsModel }) {
  const editing = model.editing;
  const [name, setName] = useState(editing?.name ?? '');
  const [description, setDescription] = useState(editing?.description ?? '');
  const [titleTemplate, setTitleTemplate] = useState(
    editing?.title_template ?? '{{automation.name}}',
  );
  const [goalTemplate, setGoalTemplate] = useState(
    editing?.goal_template ?? '',
  );
  const [triggers, setTriggers] = useState<TriggerDraft[]>([
    emptyTrigger('cron'),
  ]);
  const [tokenBudget, setTokenBudget] = useState(
    String(editing?.token_budget ?? 100000),
  );
  const [timeoutSeconds, setTimeoutSeconds] = useState(
    editing?.timeout_seconds == null ? '' : String(editing.timeout_seconds),
  );
  const [costBudget, setCostBudget] = useState(
    editing?.cost_budget_usd == null ? '' : String(editing.cost_budget_usd),
  );
  const [maxConcurrent, setMaxConcurrent] = useState(
    String(editing?.max_concurrent_runs ?? 1),
  );
  const [maxQueueDepth, setMaxQueueDepth] = useState(
    String(editing?.max_queue_depth ?? 0),
  );
  const [overflowPolicy, setOverflowPolicy] = useState<'skip' | 'queue'>(
    editing?.overflow_policy ?? 'skip',
  );
  const [rateMax, setRateMax] = useState(
    String(editing?.rate_limit_max_invocations ?? 50),
  );
  const [rateWindow, setRateWindow] = useState(
    String(editing?.rate_limit_window_seconds ?? 3600),
  );
  const [autoApprove, setAutoApprove] = useState(
    editing?.auto_approve_plan ?? true,
  );
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    setError(null);
    if (!name.trim() || !titleTemplate.trim() || !goalTemplate.trim()) {
      setError('名称、标题模板与目标模板必填');
      return;
    }
    const common = {
      name: name.trim(),
      description,
      title_template: titleTemplate,
      goal_template: goalTemplate,
      token_budget: numberOrUndefined(tokenBudget) ?? null,
      timeout_seconds: numberOrUndefined(timeoutSeconds) ?? null,
      cost_budget_usd: numberOrUndefined(costBudget) ?? null,
      max_concurrent_runs: numberOrUndefined(maxConcurrent) ?? null,
      max_queue_depth: numberOrUndefined(maxQueueDepth) ?? 0,
      overflow_policy: overflowPolicy,
      rate_limit_max_invocations: numberOrUndefined(rateMax) ?? null,
      rate_limit_window_seconds: numberOrUndefined(rateWindow) ?? null,
      auto_approve_plan: autoApprove,
      notify_channels: ['in_app'],
    };
    try {
      if (editing) {
        const patch: AutomationPatch = { ...common };
        await model.updateMutation.mutateAsync({ id: editing.id, body: patch });
      } else {
        if (triggers.length === 0) {
          setError('至少添加一个触发器');
          return;
        }
        const body: AutomationInput = {
          ...common,
          triggers: triggers.map(parseTrigger),
        };
        await model.createMutation.mutateAsync(body);
      }
    } catch (caught) {
      if (caught instanceof Error) setError(caught.message);
    }
  };

  const pending =
    model.createMutation.isPending || model.updateMutation.isPending;

  return (
    <Dialog
      open={model.formOpen}
      onOpenChange={(open) => {
        if (!open) model.closeForm();
      }}
      title={editing ? '编辑自动化' : '新建自动化'}
      description="多个触发器之间是 OR 关系;任务模板支持 {{automation.name}}、{{trigger.kind}}、{{event.type}}、{{payload.key}} 等白名单占位符。"
      footer={
        <>
          <ConsoleButton variant="secondary" onClick={model.closeForm}>
            取消
          </ConsoleButton>
          <ConsoleButton
            variant="primary"
            onClick={() => void submit()}
            disabled={pending}
          >
            {pending ? '保存中…' : '保存'}
          </ConsoleButton>
        </>
      }
    >
      <div className="space-y-3">
        <div className="grid grid-cols-2 gap-3">
          <Field label="名称" htmlFor="automation-name">
            <Input
              id="automation-name"
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </Field>
          <Field label="说明" htmlFor="automation-description">
            <Input
              id="automation-description"
              value={description}
              onChange={(event) => setDescription(event.target.value)}
            />
          </Field>
        </div>
        <Field label="运行标题模板" htmlFor="automation-title-template">
          <Input
            id="automation-title-template"
            value={titleTemplate}
            onChange={(event) => setTitleTemplate(event.target.value)}
          />
        </Field>
        <Field
          label="任务目标模板"
          htmlFor="automation-goal-template"
          hint="渲染成自动化 run 的 goal;外部事件内容只按纯文本替换,不会二次展开。"
        >
          <Textarea
            id="automation-goal-template"
            rows={4}
            value={goalTemplate}
            onChange={(event) => setGoalTemplate(event.target.value)}
          />
        </Field>

        {editing ? (
          <p className="rounded-md border border-ha-border bg-ha-panel px-3 py-2 text-[12px] text-ha-muted">
            触发器在详情抽屉里管理(可启停、轮换 API token、删除或新增)。
          </p>
        ) : (
          <TriggerEditor triggers={triggers} onChange={setTriggers} />
        )}

        <section className="grid grid-cols-2 gap-3 rounded-md border border-ha-border p-3">
          <Field label="每次 token 预算" htmlFor="automation-token">
            <Input
              id="automation-token"
              type="number"
              min={1000}
              value={tokenBudget}
              onChange={(event) => setTokenBudget(event.target.value)}
            />
          </Field>
          <Field label="墙钟超时(秒)" htmlFor="automation-timeout">
            <Input
              id="automation-timeout"
              type="number"
              min={0}
              placeholder="平台默认"
              value={timeoutSeconds}
              onChange={(event) => setTimeoutSeconds(event.target.value)}
            />
          </Field>
          <Field label="金额预算(USD)" htmlFor="automation-cost">
            <Input
              id="automation-cost"
              type="number"
              min={0}
              step="0.01"
              placeholder="不额外限制"
              value={costBudget}
              onChange={(event) => setCostBudget(event.target.value)}
            />
          </Field>
          <Field label="最大并发" htmlFor="automation-concurrent">
            <Input
              id="automation-concurrent"
              type="number"
              min={1}
              max={5}
              value={maxConcurrent}
              onChange={(event) => setMaxConcurrent(event.target.value)}
            />
          </Field>
          <Field label="队列深度" htmlFor="automation-queue">
            <Input
              id="automation-queue"
              type="number"
              min={0}
              max={50}
              value={maxQueueDepth}
              onChange={(event) => setMaxQueueDepth(event.target.value)}
            />
          </Field>
          <Field label="并发溢出策略" htmlFor="automation-overflow">
            <select
              id="automation-overflow"
              className={inputClass}
              value={overflowPolicy}
              onChange={(event) =>
                setOverflowPolicy(event.target.value as 'skip' | 'queue')
              }
            >
              <option value="skip">跳过</option>
              <option value="queue">排队</option>
            </select>
          </Field>
          <Field label="滚动窗口次数上限" htmlFor="automation-rate-max">
            <Input
              id="automation-rate-max"
              type="number"
              min={1}
              value={rateMax}
              onChange={(event) => setRateMax(event.target.value)}
            />
          </Field>
          <Field label="滚动窗口(秒)" htmlFor="automation-rate-window">
            <Input
              id="automation-rate-window"
              type="number"
              min={60}
              value={rateWindow}
              onChange={(event) => setRateWindow(event.target.value)}
            />
          </Field>
          <label className="col-span-2 flex items-center gap-2 text-[12px] text-ha-muted">
            <input
              type="checkbox"
              checked={autoApprove}
              onChange={(event) => setAutoApprove(event.target.checked)}
            />
            自动批准计划(DANGER 工具仍按账号审批策略,未放行会暂停并通知)
          </label>
        </section>
        {error ? (
          <p role="alert" className="text-[12px] text-ha-danger">
            {error}
          </p>
        ) : null}
      </div>
    </Dialog>
  );
}
