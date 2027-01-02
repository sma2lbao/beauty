import { useEffect, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router';

import { ExecutionPanel } from '@/features/chat/execution-panel';
import { SandboxFileViewer } from '@/features/sandbox/sandbox-file-viewer';
import type { SandboxViewerTab } from '@/features/sandbox/sandbox-file-viewer';
import { ConsoleStatusBar } from '@/components/console/status-bar';
import { ConsoleTopbar } from '@/components/console/topbar';
import type { SendMode } from '@/lib/conversations-api';
import type { RepoRef } from '@/lib/git-repo-api';
import { isRunTerminal } from '@/lib/presentation';
import { isUnauthorized } from '@/lib/runs-api';
import type { RunStatus } from '@/lib/runs-api';
import { toSandboxPath } from '@/lib/sandbox-tree';
import { useUiStore } from '@/stores/ui-store';

import { RunFooterAction } from './approval-block';
import { ChatComposer } from './composer';
import { ChatMessageList } from './message-list';
import { ComposerContextMeter } from './session-stats/composer-context-meter';
import { SessionStatsButton } from './session-stats/session-stats-button';
import { useChatActions } from './use-chat-actions';
import { useChatQueries } from './use-chat-queries';
import { useChatStream } from './use-chat-stream';
import {
  useConversationSandbox,
  useSandboxRefresh,
} from './use-conversation-sandbox';

/**
 * 打开中的文件查看器。
 *
 * 带上 conversationId:切换会话时旧浮层自动失效(渲染期判断),
 * 不需要 effect 里 setState。
 */
type OpenFile = {
  conversationId: string;
  path: string;
  tab: SandboxViewerTab;
};

/** 当前展开的交付物面板:带 conversationId/runId 归属与是否自动展开。 */
type ArtifactPanel = {
  conversationId: string;
  runId: string;
  auto: boolean;
};

type PreviousRun = {
  conversationId: string | null;
  runId: string | null;
  status: RunStatus | null;
};

/** 会话工作台页:只做 URL/输入选项与三个域 hook 的装配,外加控制台外壳。 */
export function ChatPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const conversationParam = searchParams.get('conversation');
  const newFlag = searchParams.get('new') === '1';
  const skillParam = searchParams.get('skill');
  const mcpParam = searchParams.get('mcp');
  const [sendMode, setSendMode] = useState<SendMode>('auto');
  const [skillOverride, setSkillOverride] = useState<string | null>(null);
  const [mcpOverride, setMcpOverride] = useState<string | null>(null);
  const [modelOverride, setModelOverride] = useState<{
    conversationId: string | null;
    modelId: string;
  } | null>(null);
  // 新会话的仓库/分支绑定先留在本地,首条消息建会话时随 repo_ref 落库;
  // 已有会话以服务端返回的 repo_ref 为准(只读展示)。
  const [repoOverride, setRepoOverride] = useState<{
    conversationId: string | null;
    repo: RepoRef | null;
  } | null>(null);
  const [artifactPanel, setArtifactPanel] = useState<ArtifactPanel | null>(
    null,
  );
  const dismissedArtifactRunsRef = useRef<Set<string>>(new Set());
  const previousRunRef = useRef<PreviousRun>({
    conversationId: null,
    runId: null,
    status: null,
  });
  const [openFile, setOpenFile] = useState<OpenFile | null>(null);
  // 本轮显式引用的连接器 provider(能力绑定,多选;不随发送清空)。
  const [selectedConnectors, setSelectedConnectors] = useState<string[]>([]);
  const toggleConnector = (provider: string) =>
    setSelectedConnectors((previous) =>
      previous.includes(provider)
        ? previous.filter((item) => item !== provider)
        : [...previous, provider],
    );

  // 会话选择以 URL 为唯一来源;?skill/&mcp 是默认值,手动切换后以本地选择为准
  const activeConversationId = newFlag ? null : conversationParam;
  const selectedSkill = skillOverride ?? skillParam ?? '';
  const selectedMcp = mcpOverride ?? mcpParam ?? '';
  const queries = useChatQueries(activeConversationId);
  const actions = useChatActions(queries.activeRunId);
  // 会话默认模型以服务端为准;本地 override 只对当前会话生效(切走自动失效)。
  // 新会话还没有 id,选中的模型先留在本地,发送时随建会话一起带上(C1 §6.3)。
  const conversationModel = queries.conversation?.model ?? '';
  const selectedModel =
    modelOverride && modelOverride.conversationId === activeConversationId
      ? modelOverride.modelId
      : conversationModel;
  const changeModel = (modelId: string) => {
    setModelOverride({ conversationId: activeConversationId, modelId });
    // 已有会话立即 PATCH(空串 = 回到默认模型);新会话不落库,等首条消息建会话时带
    if (activeConversationId) {
      actions.updateModel(activeConversationId, modelId || null);
    }
  };
  const selectedRepoRef = activeConversationId
    ? (queries.conversation?.repo_ref ?? null)
    : repoOverride?.conversationId === null
      ? repoOverride.repo
      : null;
  const changeRepo = (repo: RepoRef | null) => {
    setRepoOverride({ conversationId: activeConversationId, repo });
  };
  const stream = useChatStream({
    activeConversationId,
    activeWorkspaceId: queries.activeWorkspaceId,
    // 编辑重发/重新生成成功后要失效「当前 run」:旧的 run 可能被新的一轮替换
    activeRunId: queries.activeRunId,
    sendMode,
    selectedSkill,
    selectedMcp,
    selectedModel,
    repoRef: selectedRepoRef,
    selectedConnectors,
    mcpServerName: queries.mcpServerName,
    connectorName: queries.connectorName,
    settleConversation: queries.settleConversation,
    setManualRun: queries.setManualRun,
  });
  /** /new:清空本轮输入,保留工作区跳到新会话。 */
  const startNewConversation = () => {
    stream.setDraft('');
    stream.attachments.clear();
    stream.setContextRefs([]);
    setSelectedConnectors([]);
    const params = new URLSearchParams();
    if (queries.activeWorkspaceId) {
      params.set('workspace', queries.activeWorkspaceId);
    }
    params.set('new', '1');
    navigate(`/?${params.toString()}`);
  };
  // 会话沙箱:文件树、终端、文件查看器共用同一份缓存。
  const sandbox = useConversationSandbox(activeConversationId);
  useSandboxRefresh(activeConversationId, queries.toolCalls.length);
  // 通知 watcher 用:声明"用户正盯着的会话",该会话的状态变化只记录不弹 toast
  const setCurrentConversation = useUiStore(
    (state) => state.setCurrentConversation,
  );
  useEffect(() => {
    setCurrentConversation(activeConversationId);
    return () => setCurrentConversation(null);
  }, [activeConversationId, setCurrentConversation]);

  // run 由非终态进入 completed:自动展开交付物面板(历史已完成会话不触发)。
  // 状态以「同一 conversationId + runId 上一次观察到的 status」判断,首次加载
  // 已完成的历史 run 时没有前态,因此不会展开。
  const runLoaded = queries.run !== undefined;
  useEffect(() => {
    const previous = previousRunRef.current;
    if (!activeConversationId || !queries.activeRunId || !runLoaded) {
      if (previous.conversationId !== activeConversationId) {
        previousRunRef.current = {
          conversationId: activeConversationId,
          runId: null,
          status: null,
        };
      }
      return;
    }
    const sameRun =
      previous.conversationId === activeConversationId &&
      previous.runId === queries.activeRunId;
    const previousStatus = sameRun ? previous.status : null;
    previousRunRef.current = {
      conversationId: activeConversationId,
      runId: queries.activeRunId,
      status: queries.status,
    };
    if (
      previousStatus !== null &&
      !isRunTerminal(previousStatus) &&
      queries.status === 'completed' &&
      !dismissedArtifactRunsRef.current.has(queries.activeRunId)
    ) {
      setArtifactPanel({
        conversationId: activeConversationId,
        runId: queries.activeRunId,
        auto: true,
      });
    }
  }, [
    activeConversationId,
    queries.activeRunId,
    queries.status,
    queries.run,
    runLoaded,
  ]);

  const error = stream.visibleError ?? actions.error ?? queries.queryError;
  const activeArtifactPanel =
    artifactPanel &&
    artifactPanel.conversationId === activeConversationId &&
    artifactPanel.runId === queries.activeRunId
      ? artifactPanel
      : null;
  const showArtifact = Boolean(activeArtifactPanel);
  const toggleArtifact = () => {
    if (!activeConversationId || !queries.activeRunId) return;
    if (showArtifact) {
      dismissedArtifactRunsRef.current.add(queries.activeRunId);
      setArtifactPanel(null);
      return;
    }
    setArtifactPanel({
      conversationId: activeConversationId,
      runId: queries.activeRunId,
      auto: false,
    });
  };
  /** 自动展开后拿到空交付物列表:收起面板,不留下空壳。 */
  const collapseAutoArtifact = () => setArtifactPanel(null);

  // 切会话后旧浮层不再显示(不清理状态,等下次打开自然覆盖)。
  const viewer =
    openFile && openFile.conversationId === activeConversationId
      ? openFile
      : null;

  function showFile(path: string, tab: SandboxViewerTab) {
    if (!activeConversationId) return;
    const sandboxPath = toSandboxPath(path);
    if (!sandboxPath) return;
    setOpenFile({
      conversationId: activeConversationId,
      path: sandboxPath,
      tab,
    });
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <ConsoleTopbar
        title={queries.title}
        status={queries.activeRunId ? queries.status : null}
        workspace={queries.activeWorkspace?.name ?? null}
        model={selectedModel || null}
        statsSlot={
          <SessionStatsButton
            conversationId={activeConversationId}
            messages={queries.messages}
            modelId={selectedModel || null}
          />
        }
      />
      <div className="flex min-h-0 flex-1">
        <section className="flex min-w-0 flex-1 flex-col bg-ha-bg">
          <ChatMessageList
            queries={queries}
            actions={actions}
            stream={stream}
            activeConversationId={activeConversationId}
            showArtifact={showArtifact}
            artifactAutoOpen={Boolean(activeArtifactPanel?.auto)}
            onToggleArtifact={toggleArtifact}
            onArtifactEmpty={collapseAutoArtifact}
            onOpenFile={(path) => showFile(path, 'diff')}
            error={error}
            unauthorized={isUnauthorized(error)}
          />
          {queries.hasNoWorkspaces ? null : (
            <>
              <div className="shrink-0 px-4 pt-1 sm:px-8 lg:px-12">
                <ComposerContextMeter
                  conversationId={activeConversationId}
                  messages={queries.messages}
                  modelId={selectedModel || null}
                />
              </div>
              <ChatComposer
                queries={queries}
                stream={stream}
                sendMode={sendMode}
                onSendModeChange={setSendMode}
                selectedSkill={selectedSkill}
                onSkillChange={setSkillOverride}
                selectedMcp={selectedMcp}
                onMcpChange={setMcpOverride}
                selectedModel={selectedModel}
                onModelChange={changeModel}
                repoRef={selectedRepoRef}
                onRepoChange={changeRepo}
                repoLocked={Boolean(activeConversationId)}
                selectedConnectors={selectedConnectors}
                onToggleConnector={toggleConnector}
                connectorName={queries.connectorName}
                workspaceId={queries.activeWorkspaceId}
                sandboxId={sandbox.data?.id ?? null}
                onNewConversation={startNewConversation}
              />
            </>
          )}
        </section>
        <ExecutionPanel
          run={queries.run}
          status={queries.status}
          conversationId={activeConversationId ?? undefined}
          toolCalls={queries.toolCalls}
          steps={queries.steps}
          todos={queries.todos}
          subagents={queries.subagents}
          sandbox={sandbox.data ?? null}
          sandboxLoading={sandbox.isPending}
          sandboxError={sandbox.error instanceof Error ? sandbox.error : null}
          onRetrySandbox={() => {
            void sandbox.refetch();
          }}
          onOpenFile={(path) => showFile(path, 'content')}
          selectedFilePath={viewer?.path ?? null}
          footerAction={
            <RunFooterAction
              run={queries.run}
              status={queries.status}
              busy={actions.busy}
              onApprove={actions.approve}
              onConfirm={actions.confirmDanger}
              onCancel={actions.cancelRun}
              showArtifact={showArtifact}
              onToggleArtifact={toggleArtifact}
            />
          }
        />
      </div>
      {viewer ? (
        <SandboxFileViewer
          conversationId={activeConversationId ?? undefined}
          sandbox={sandbox.data ?? null}
          sandboxLoading={sandbox.isPending}
          sandboxError={sandbox.error instanceof Error ? sandbox.error : null}
          onRetrySandbox={() => {
            void sandbox.refetch();
          }}
          path={viewer.path}
          tab={viewer.tab}
          onTabChange={(tab) => setOpenFile({ ...viewer, tab })}
          toolCalls={queries.toolCalls}
          onClose={() => setOpenFile(null)}
        />
      ) : null}
      <ConsoleStatusBar
        items={queries.statusItems}
        right="beauty moon · 工作台"
      />
    </div>
  );
}
