'use client';

import {
  ArrowRight,
  BookOpen,
  Check,
  ChevronRight,
  Circle,
  Columns3,
  GitCompareArrows,
  LayoutGrid,
  Settings,
  Sparkles,
  Terminal,
} from 'lucide-react';

import { cn } from '@/lib/utils';
/* ── 产品预览:用真实的控制台语言拼一个小尺寸静态窗口 ─────────────── */

const PREVIEW_NAV = [
  { icon: LayoutGrid, label: '工作台', active: true },
  { icon: Columns3, label: '任务编排' },
  { icon: GitCompareArrows, label: '变更' },
  { icon: BookOpen, label: '知识库' },
  { icon: Settings, label: '设置' },
];

const PREVIEW_STEPS = [
  {
    title: '检索知识库与关联文档',
    meta: '完成 · 1.8s · 12 篇文档',
    done: true,
  },
  { title: '整理文档要点与待办', meta: '完成 · 2.1s', done: true },
  { title: '生成周报草稿', meta: '完成 · 0.9s', done: true },
  { title: '等待确认对外发布', meta: '运行中 · 3.2s', active: true },
  { title: '归档并交付周报', meta: '排队中', done: false },
];

export function ProductPreview() {
  return (
    <div
      aria-hidden="true"
      className="relative mx-auto mt-14 w-full max-w-[1120px] overflow-hidden rounded-2xl border border-ha-border bg-ha-sidebar shadow-[var(--ha-shadow-preview)]"
    >
      <div className="flex h-[420px] sm:h-[520px]">
        <div className="hidden w-[172px] shrink-0 flex-col gap-4 border-r border-ha-border p-3 md:flex">
          <div className="flex items-center justify-between">
            <span className="inline-flex items-center gap-2">
              <span className="grid h-5 w-5 place-items-center rounded-[5px] bg-ha-accent">
                <Sparkles className="h-3 w-3 text-white" />
              </span>
              <span className="text-[11px] font-semibold text-ha-text">
                beauty moon
              </span>
            </span>
            <span className="rounded-[3px] border border-ha-border-strong bg-ha-panel-2 px-1 font-mono text-[8px] text-ha-muted">
              PROD
            </span>
          </div>
          <div className="flex h-7 items-center justify-center rounded-md bg-ha-accent text-[10px] font-semibold text-white">
            + 新建任务
          </div>
          <div className="flex flex-col gap-0.5">
            {PREVIEW_NAV.map((item) => (
              <span
                key={item.label}
                className={cn(
                  'flex h-6 items-center gap-2 rounded-md px-2 text-[10px]',
                  item.active ? 'bg-ha-active text-ha-text' : 'text-ha-text-3',
                )}
              >
                <item.icon className="h-3 w-3" />
                {item.label}
              </span>
            ))}
          </div>
          <div className="mt-1 flex flex-col gap-2">
            <span className="px-1 text-[8px] font-semibold text-ha-dim">
              最近会话
            </span>
            {[
              {
                title: '把本周文档整理成周报',
                meta: '运行中 · 12 分钟前',
                tone: 'bg-ha-info',
              },
              {
                title: '修复 webhook 重试竞态',
                meta: '已完成 · 1 小时前',
                tone: 'bg-ha-success',
              },
              {
                title: '补齐 /v2/orders 契约测试',
                meta: '待审核 · 昨天',
                tone: 'bg-ha-warning',
              },
            ].map((item) => (
              <span
                key={item.title}
                className={cn(
                  'flex items-start gap-1.5 rounded-md px-1.5 py-1.5',
                  item.title === '把本周文档整理成周报' && 'bg-ha-active',
                )}
              >
                <span
                  className={cn(
                    'mt-1 h-1.5 w-1.5 shrink-0 rounded-full',
                    item.tone,
                  )}
                />
                <span className="min-w-0">
                  <span className="block truncate text-[9px] text-ha-text-2">
                    {item.title}
                  </span>
                  <span className="mt-0.5 block font-mono text-[8px] text-ha-dim">
                    {item.meta}
                  </span>
                </span>
              </span>
            ))}
          </div>
        </div>

        <div className="flex min-w-0 flex-1 flex-col">
          <div className="flex h-8 shrink-0 items-center justify-between border-b border-ha-border px-3">
            <span className="flex items-center gap-1.5 font-mono text-[8px] text-ha-dim">
              beauty moon
              <ChevronRight className="h-2 w-2 text-ha-ghost" />
              工作台
              <ChevronRight className="h-2 w-2 text-ha-ghost" />
              <span className="text-[9px] font-semibold text-ha-text">
                会话 #A12F
              </span>
            </span>
            <span className="flex items-center gap-1.5">
              <span className="h-5 items-center gap-1 rounded border border-ha-border-strong bg-ha-panel-2 px-1.5 font-mono text-[8px] text-ha-text-2 sm:inline-flex">
                自动路由
              </span>
              <span className="inline-flex h-5 items-center gap-1 rounded border border-ha-info-border bg-ha-info-bg px-1.5 text-[8px] text-ha-info">
                <span className="h-1 w-1 animate-pulse rounded-full bg-ha-info" />
                执行中
              </span>
            </span>
          </div>

          <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-hidden p-3 sm:p-4">
            <div>
              <span className="font-mono text-[8px] text-ha-faint">
                你 · 12:04
              </span>
              <p className="mt-1 text-[10px] leading-4 text-ha-text-body sm:text-[11px]">
                把本周文档整理成周报,顺带列出需要我确认的待办。
              </p>
            </div>
            <div className="flex flex-col gap-2">
              <span className="flex items-center gap-1.5">
                <span className="grid h-3.5 w-3.5 place-items-center rounded-[4px] bg-ha-accent-bg">
                  <Sparkles className="h-2 w-2 text-ha-accent-soft" />
                </span>
                <span className="text-[9px] font-semibold text-ha-text">
                  beauty moon Agent
                </span>
                <span className="font-mono text-[8px] text-ha-dim">
                  已执行 4 步 · 8m 12s
                </span>
              </span>
              <p className="text-[10px] leading-4 text-ha-text-2">
                已读完本周 12
                篇文档,按项目归了三类;周报草稿在生成,对外写入前会等你确认。
              </p>
              <div className="flex items-center gap-2 rounded-md border border-ha-border bg-ha-panel px-2 py-1.5">
                <Terminal className="h-2.5 w-2.5 text-ha-muted" />
                <span className="font-mono text-[8px] font-medium text-ha-text-body">
                  search_knowledge
                </span>
                <span className="truncate font-mono text-[8px] text-ha-dim">
                  top_k=8
                </span>
                <span className="ml-auto font-mono text-[8px] font-medium text-ha-success">
                  完成 · 0.6s
                </span>
              </div>
              <div className="rounded-md border border-ha-info-border bg-ha-info-bg px-2 py-1.5">
                <div className="flex items-center gap-2">
                  <Terminal className="h-2.5 w-2.5 text-ha-info" />
                  <span className="font-mono text-[8px] font-medium text-ha-text-body">
                    draft_weekly_report
                  </span>
                  <span className="truncate font-mono text-[8px] text-ha-dim">
                    第 2 段
                  </span>
                  <span className="ml-auto font-mono text-[8px] font-medium text-ha-info">
                    运行中 · 2.1s
                  </span>
                </div>
                <div className="mt-1.5 h-[2px] overflow-hidden rounded-full bg-ha-info-track">
                  <div className="h-full w-1/2 rounded-full bg-ha-info" />
                </div>
              </div>
            </div>

            <div className="mt-auto rounded-md border border-ha-border-strong bg-ha-panel p-2">
              <span className="block text-[9px] text-ha-dim">
                描述下一步任务,或说说你想调整的地方…
              </span>
              <div className="mt-1.5 flex items-center justify-between">
                <span className="font-mono text-[8px] text-ha-faint">
                  自动分流
                </span>
                <span className="grid h-4 w-4 place-items-center rounded bg-ha-accent">
                  <ArrowRight className="h-2.5 w-2.5 -rotate-90 text-white" />
                </span>
              </div>
            </div>
          </div>
        </div>

        <div className="hidden w-[190px] shrink-0 flex-col border-l border-ha-border lg:flex">
          <div className="flex h-9 items-center gap-1.5 border-b border-ha-border px-2">
            <span className="rounded bg-ha-active px-1.5 py-0.5 text-[9px] font-semibold text-ha-text">
              执行步骤
            </span>
            <span className="px-1 text-[9px] text-ha-muted">变更</span>
            <span className="px-1 text-[9px] text-ha-muted">终端</span>
          </div>
          <div className="flex flex-col gap-1.5 p-2">
            {PREVIEW_STEPS.map((step) => (
              <span
                key={step.title}
                className={cn(
                  'flex items-start gap-1.5 rounded-md border px-1.5 py-1.5',
                  step.active
                    ? 'border-ha-info-border bg-ha-info-bg'
                    : 'border-ha-border bg-ha-panel',
                )}
              >
                {step.done ? (
                  <span className="mt-0.5 grid h-2.5 w-2.5 place-items-center rounded-full border border-ha-success bg-ha-success-bg">
                    <Check className="h-1.5 w-1.5 text-ha-success" />
                  </span>
                ) : step.active ? (
                  <Circle className="mt-0.5 h-2.5 w-2.5 text-ha-info" />
                ) : (
                  <Circle className="mt-0.5 h-2.5 w-2.5 text-ha-ghost" />
                )}
                <span className="min-w-0">
                  <span className="block truncate text-[8px] text-ha-text-body">
                    {step.title}
                  </span>
                  <span
                    className={cn(
                      'mt-0.5 block truncate font-mono text-[7px]',
                      step.active ? 'text-ha-info' : 'text-ha-dim',
                    )}
                  >
                    {step.meta}
                  </span>
                </span>
              </span>
            ))}
          </div>
        </div>
      </div>
      <div className="pointer-events-none absolute inset-x-0 bottom-0 h-16 bg-gradient-to-t from-ha-sidebar to-transparent" />
    </div>
  );
}
