/**
 * 工具调用卡:工作台里 read_file / edit_file 这类条目的真实数据版。
 *
 * 事件 run.tool.called.v1 的核心字段是 name/arguments/ok/detail(见后端 ToolCallRecord),
 * detail 里若是 unified diff 就按增删行渲染,否则按结果文本展示。
 * P1 受控写起后端还会补 risk/decision/error_code/duration_ms/paths/sha256 等富字段;
 * 富字段全部可缺省——旧数据只显示核心信息,不渲染空块。
 *
 * 写工具待人工确认时(error_code=tool.confirmation_required + confirmation_id),
 * 卡片就地挂一张确认区(ToolConfirmationCard),并把标题栏状态切成「待确认」。
 */
import { ChevronDown, ChevronRight, Terminal } from 'lucide-react';
import { useState } from 'react';

import { DiffRows } from '@/components/console/diff-view';
import {
  formatDuration,
  parseUnifiedDiff,
  summarizeArguments,
  toneClasses,
  type ToolCall,
  type ToolDecision,
  type ToolRisk,
} from '@/lib/presentation';
import { useConversationToolCall } from '@/lib/tool-calls-api';
import { cn } from '@/lib/utils';

import { ConnectorRecoveryCard } from './connector-recovery-card';
import {
  ToolConfirmationCard,
  type ToolConfirmationStatus,
} from './tool-confirmation-card';

/** 风险徽标:read 最克制、write 用警告色、danger 用危险色(靠色阶而不是描边堆叠)。 */
const RISK_BADGES: Record<
  ToolRisk,
  { label: string; tone: 'neutral' | 'warning' | 'danger' }
> = {
  read: { label: '只读', tone: 'neutral' },
  write: { label: '写入', tone: 'warning' },
  danger: { label: '危险', tone: 'danger' },
};

const DECISION_LABELS: Record<ToolDecision, string> = {
  auto: '自动',
  approved: '已确认',
};

/** paths 展示上限:多出的折叠成「+N」,避免长路径列表把卡片撑高。 */
const MAX_VISIBLE_PATHS = 3;

/** sha256 只展示前 8 位,够人眼比对又不挤占布局。 */
function shortSha(value: string): string {
  return value.slice(0, 8);
}

/** 确认收尾后标题栏显示的结果文案。 */
const CONFIRMATION_STATUS_LABELS: Record<ToolConfirmationStatus, string> = {
  confirmed: '完成',
  failed: '失败',
  cancelled: '已取消',
  resolved: '已处理',
};

export function ToolCallCard({
  call,
  live = false,
  defaultOpen = false,
  conversationId,
  onOpenFile,
}: {
  call: ToolCall;
  live?: boolean;
  defaultOpen?: boolean;
  /** 所属会话:写工具待确认时确认区需要它来回调 confirm/cancel 并刷新消息。 */
  conversationId?: string;
  /** 点路径时打开文件查看器;不传则路径保持纯文本(其他页面复用本卡片不受影响)。 */
  onOpenFile?: (path: string) => void;
}) {
  const [override, setOverride] = useState<boolean | null>(null);
  const [confirmationStatus, setConfirmationStatus] =
    useState<ToolConfirmationStatus | null>(null);
  // 工具结果分层:卡片内只带 200 字符摘要;完整补丁按需回查审计
  const [showFull, setShowFull] = useState(false);
  const open = override ?? (defaultOpen || live);
  const rows = call.detail ? parseUnifiedDiff(call.detail) : null;
  const canFetchFull = Boolean(
    conversationId && call.toolCallId && call.decision,
  );
  const pendingConfirmation = Boolean(
    call.errorCode === 'tool.confirmation_required' &&
    call.confirmationId &&
    conversationId,
  );
  const status = live
    ? '运行中'
    : confirmationStatus
      ? CONFIRMATION_STATUS_LABELS[confirmationStatus]
      : call.ok
        ? '完成'
        : pendingConfirmation
          ? '待确认'
          : '失败';
  const duration = formatDuration(call.durationMs);
  const risk = call.risk ? RISK_BADGES[call.risk] : null;
  const paths = call.paths ?? [];
  const visiblePaths = paths.slice(0, MAX_VISIBLE_PATHS);
  const hiddenPathCount = paths.length - visiblePaths.length;
  const sha256Before = call.sha256Before ? shortSha(call.sha256Before) : '';
  const sha256After = call.sha256After ? shortSha(call.sha256After) : '';
  const hasMeta = Boolean(
    call.decision ||
    call.errorCode ||
    call.resultChars !== undefined ||
    call.truncated ||
    paths.length > 0 ||
    sha256Before ||
    sha256After,
  );
  const statusNote = live ? '执行中' : duration;
  const outputPieces = [
    call.resultChars !== undefined ? call.resultChars + ' 字符' : '',
    call.truncated ? '已截断' : '',
  ].filter(Boolean);

  return (
    <div
      className={cn(
        'overflow-hidden rounded-lg border bg-ha-panel',
        live ? 'border-ha-info-border' : 'border-ha-border',
      )}
    >
      <button
        type="button"
        onClick={() => setOverride((prev) => !(prev ?? open))}
        aria-expanded={open}
        className="flex w-full items-center gap-2 px-3 py-2 text-left transition-colors hover:bg-ha-panel-2"
      >
        <span className="shrink-0 text-ha-faint">
          {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
        </span>
        <Terminal size={13} className="shrink-0 text-ha-muted" />
        <span className="shrink-0 font-mono text-[12px] font-medium text-ha-text-body">
          {call.name}
        </span>
        {risk ? (
          <span
            className={cn(
              'inline-flex h-[18px] shrink-0 items-center rounded-[4px] px-1.5 font-mono text-[10px] leading-none',
              toneClasses(risk.tone).soft,
            )}
          >
            {risk.label}
          </span>
        ) : null}
        <span className="min-w-0 flex-1 truncate font-mono text-[11px] text-ha-dim">
          {summarizeArguments(call.arguments)}
        </span>
        <span
          className={cn(
            'shrink-0 font-mono text-[11px] font-medium',
            live
              ? 'text-ha-info'
              : confirmationStatus
                ? confirmationStatus === 'confirmed'
                  ? 'text-ha-success'
                  : confirmationStatus === 'failed'
                    ? 'text-ha-danger'
                    : 'text-ha-dim'
                : call.ok
                  ? 'text-ha-success'
                  : pendingConfirmation
                    ? 'text-ha-warning'
                    : 'text-ha-danger',
          )}
        >
          {status}
          {statusNote ? ' · ' + statusNote : ''}
        </span>
      </button>

      {pendingConfirmation && call.confirmationId && conversationId ? (
        <ToolConfirmationCard
          conversationId={conversationId}
          confirmationId={call.confirmationId}
          argumentsText={call.arguments}
          expiresAt={call.confirmationExpiresAt}
          onSettled={setConfirmationStatus}
        />
      ) : null}

      {call.ok ? null : (
        <ConnectorRecoveryCard
          errorCode={call.errorCode}
          toolName={call.name}
        />
      )}

      {open && (call.detail || hasMeta) ? (
        <div className="border-t border-ha-border">
          <div className="flex items-center justify-between gap-3 px-3 py-2">
            <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-ha-faint">
              {call.detail ? '结果' : '详情'}
            </span>
            <span className="font-mono text-[11px] text-ha-faint">
              #{call.seq}
            </span>
          </div>

          {hasMeta ? (
            <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 px-3 pb-2 font-mono text-[11px] leading-[16px]">
              {call.decision ? (
                <>
                  <dt className="text-ha-faint">决策</dt>
                  <dd className="text-ha-muted">
                    {DECISION_LABELS[call.decision]}
                  </dd>
                </>
              ) : null}
              {call.errorCode ? (
                <>
                  <dt className="text-ha-faint">错误码</dt>
                  <dd className="break-all text-ha-danger">{call.errorCode}</dd>
                </>
              ) : null}
              {outputPieces.length > 0 ? (
                <>
                  <dt className="text-ha-faint">输出</dt>
                  <dd className="text-ha-muted">{outputPieces.join(' · ')}</dd>
                </>
              ) : null}
              {sha256Before || sha256After ? (
                <>
                  <dt className="text-ha-faint">sha256</dt>
                  <dd className="truncate text-ha-muted">
                    {(sha256Before || '-') + ' → ' + (sha256After || '-')}
                  </dd>
                </>
              ) : null}
              {paths.length > 0 ? (
                <>
                  <dt className="text-ha-faint">路径</dt>
                  <dd className="flex min-w-0 flex-wrap items-center gap-1">
                    {visiblePaths.map((path, index) =>
                      onOpenFile ? (
                        <button
                          key={path + ':' + index}
                          type="button"
                          title={path + '（点击查看文件）'}
                          aria-label={'查看文件 ' + path}
                          onClick={() => onOpenFile(path)}
                          className="max-w-[240px] truncate rounded-[3px] bg-ha-panel-2 px-1 py-0.5 text-ha-muted underline decoration-ha-ghost decoration-dotted transition-colors hover:bg-ha-accent-soft hover:text-ha-text"
                        >
                          {path}
                        </button>
                      ) : (
                        <span
                          key={path + ':' + index}
                          title={path}
                          className="max-w-[240px] truncate rounded-[3px] bg-ha-panel-2 px-1 py-0.5 text-ha-muted"
                        >
                          {path}
                        </span>
                      ),
                    )}
                    {hiddenPathCount > 0 ? (
                      <span className="text-ha-faint">
                        {'+' + hiddenPathCount}
                      </span>
                    ) : null}
                  </dd>
                </>
              ) : null}
            </dl>
          ) : null}

          {call.detail ? (
            rows ? (
              <DiffRows rows={rows} className="max-h-72 overflow-auto pb-2" />
            ) : (
              <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-words px-3 pb-3 font-mono text-[12px] leading-[20px] text-ha-muted">
                {call.detail}
              </pre>
            )
          ) : null}

          {canFetchFull ? (
            <div className="border-t border-ha-border px-3 py-2">
              <button
                type="button"
                onClick={() => setShowFull((previous) => !previous)}
                className="font-mono text-[11px] text-ha-accent-soft transition-colors hover:text-ha-text"
              >
                {showFull ? '收起完整结果' : '查看完整结果'}
              </button>
              {showFull && conversationId && call.toolCallId ? (
                <FullToolResult
                  conversationId={conversationId}
                  toolCallId={call.toolCallId}
                />
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

/**
 * 工具结果全文(按需):只有用户点开"查看完整结果"时才挂载并发请求,
 * 避免每张历史工具卡都打一次审计端点。补丁由 tool-service 生成,不在前端
 * 从参数重建(事件参数最多 2000 字符)。
 */
function FullToolResult({
  conversationId,
  toolCallId,
}: {
  conversationId: string;
  toolCallId: string;
}) {
  const fullResult = useConversationToolCall(conversationId, toolCallId);
  if (fullResult.isLoading) {
    return (
      <p className="mt-2 font-mono text-[11px] text-ha-faint">加载完整结果…</p>
    );
  }
  if (fullResult.isError) {
    return (
      <p className="mt-2 font-mono text-[11px] text-ha-danger">
        完整结果不可用(审计服务未启用或记录已过期)
      </p>
    );
  }
  const record = fullResult.data;
  if (!record) {
    return null;
  }
  const patchRows = record.patch ? parseUnifiedDiff(record.patch) : null;
  return (
    <div className="mt-2 space-y-2">
      {record.patch ? (
        patchRows ? (
          <DiffRows rows={patchRows} className="max-h-72 overflow-auto" />
        ) : (
          <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-words font-mono text-[12px] leading-[20px] text-ha-muted">
            {record.patch}
          </pre>
        )
      ) : (
        <p className="font-mono text-[11px] text-ha-faint">
          该工具没有可展开的补丁;审计仅保留摘要与元数据。
        </p>
      )}
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 font-mono text-[11px] leading-[16px]">
        <dt className="text-ha-faint">增删</dt>
        <dd className="text-ha-muted">
          {`+${record.linesAdded ?? 0} / -${record.linesRemoved ?? 0}`}
        </dd>
        <dt className="text-ha-faint">字符</dt>
        <dd className="text-ha-muted">{record.resultChars ?? 0}</dd>
        {record.truncated || record.patchTruncated ? (
          <>
            <dt className="text-ha-faint">截断</dt>
            <dd className="text-ha-warning">已截断</dd>
          </>
        ) : null}
      </dl>
    </div>
  );
}
