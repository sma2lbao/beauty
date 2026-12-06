'use client';

import { cn } from '@/lib/utils';
export function CapabilityVisual({
  kind,
}: {
  kind: 'board' | 'steps' | 'diff';
}) {
  if (kind === 'board') {
    return (
      <div className="flex h-[320px] gap-2.5 rounded-xl border border-ha-border bg-ha-sidebar p-5">
        {[
          {
            title: '待启动 · 2',
            tone: 'text-ha-muted',
            cards: [
              {
                title: '接入 Stripe Webhook 重试',
                tone: 'border-ha-border-strong bg-ha-panel-2',
              },
              {
                title: '更新 OpenAPI 契约文档',
                tone: 'border-ha-border-strong bg-ha-panel-2',
              },
            ],
          },
          {
            title: '执行中 · 3',
            tone: 'text-ha-info',
            cards: [
              {
                title: '重构 auth 中间件鉴权链路',
                tone: 'border-ha-info-border bg-ha-info-bg',
              },
              {
                title: '迁移日志到结构化输出',
                tone: 'border-ha-info-border bg-ha-info-bg',
              },
            ],
          },
          {
            title: '待审核 · 2',
            tone: 'text-ha-warning',
            cards: [
              {
                title: '缓存层读写穿透修复',
                tone: 'border-ha-warning-border bg-ha-warning-bg',
              },
            ],
          },
        ].map((column) => (
          <div
            key={column.title}
            className="flex min-w-0 flex-1 flex-col gap-2"
          >
            <span
              className={cn(
                'rounded-md bg-ha-panel px-2.5 py-1.5 font-mono text-[11px] font-medium',
                column.tone,
              )}
            >
              {column.title}
            </span>
            {column.cards.map((card) => (
              <span
                key={card.title}
                className={cn(
                  'rounded-md border px-2.5 py-2.5 text-[11px] leading-4 text-ha-text-2',
                  card.tone,
                )}
              >
                {card.title}
              </span>
            ))}
          </div>
        ))}
      </div>
    );
  }

  if (kind === 'steps') {
    return (
      <div className="flex h-[320px] flex-col gap-2.5 rounded-xl border border-ha-border bg-ha-sidebar p-5">
        {[
          { title: '扫描仓库结构与依赖关系', state: '完成', done: true },
          { title: '写入 session-guard.ts', state: '运行中', active: true },
          { title: '运行测试套件并回归', state: '排队中' },
          { title: '提交 PR 并请求人工评审', state: '排队中' },
        ].map((step) => (
          <div
            key={step.title}
            className={cn(
              'flex items-center gap-2.5 rounded-lg border px-3.5 py-3',
              step.active
                ? 'border-ha-info-border bg-ha-info-bg'
                : 'border-ha-border bg-ha-panel',
            )}
          >
            <span
              className={cn(
                'h-[7px] w-[7px] shrink-0 rounded-full',
                step.done
                  ? 'bg-ha-success'
                  : step.active
                    ? 'animate-pulse bg-ha-info'
                    : 'bg-ha-ghost',
              )}
            />
            <span
              className={cn(
                'min-w-0 flex-1 truncate text-[12px]',
                step.done || step.active
                  ? 'text-ha-text-body'
                  : 'text-ha-muted',
              )}
            >
              {step.title}
            </span>
            <span
              className={cn(
                'shrink-0 font-mono text-[11px] font-medium',
                step.done
                  ? 'text-ha-success'
                  : step.active
                    ? 'text-ha-info'
                    : 'text-ha-faint',
              )}
            >
              {step.state}
            </span>
          </div>
        ))}
      </div>
    );
  }

  return (
    <div className="flex h-[320px] flex-col gap-2 rounded-xl border border-ha-border bg-ha-sidebar p-5 font-mono text-[12px] leading-5">
      <span className="rounded-md bg-ha-panel-3 px-3 py-1 text-[11px] text-ha-faint">
        @@ -42,7 +42,26 @@ session-guard.ts
      </span>
      <span className="rounded-md bg-ha-diff-del-bg px-3 py-1 text-ha-diff-del-text">
        - const session = req.cookies?.sid;
      </span>
      <span className="rounded-md bg-ha-diff-add-bg px-3 py-1 text-ha-diff-add-text">
        + const session = await resolveSession(req);
      </span>
      <span className="rounded-md bg-ha-diff-add-bg px-3 py-1 text-ha-diff-add-text">
        + if (!session) return guard.reject(res, 401);
      </span>
      <span className="px-3 py-1 text-ha-dim"> return next();</span>
      <span className="rounded-md bg-ha-diff-add-bg px-3 py-1 text-ha-diff-add-text">
        + await guard.attach(session);
      </span>
    </div>
  );
}
