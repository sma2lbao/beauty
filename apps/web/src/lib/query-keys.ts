/**
 * react-query 缓存键唯一真源(R-09):components/pages 此前散落的 queryKey
 * 数组字面量收敛到本工厂。**形状与顺序和收敛前逐处一致**(react-query
 * 按数组序列做哈希,形状变了缓存与失效行为就变),替换时只换写法、不改值。
 *
 * 分组约定:域内细粒度键(如 keys.run.detail(id))供 useQuery/单键失效;
 * 域级前缀键(如 keys.runs)供 invalidateQueries 前缀匹配(命中全部
 * 以该前缀开头的键,与原 `['runs']` 字面量行为等价)。
 */

export const queryKeys = {
  /** 运行域:['runs'] 列表前缀 / ['run', id] 详情。 */
  runs: ['runs'] as const,
  /** run 列表分页:['runs', 'page', q](q 为空串 = 不加搜索);看板与侧栏共用。 */
  runsPage: (q: string) => ['runs', 'page', q] as const,
  run: (runId: string) => ['run', runId] as const,
  /** 执行计划:['plan', runId]。 */
  plan: (runId: string) => ['plan', runId] as const,
  /** 追加指令:['instructions', runId]。 */
  instructions: (runId: string) => ['instructions', runId] as const,
  /** 执行步骤投影:['run-steps', runId]。 */
  runSteps: (runId: string) => ['run-steps', runId] as const,
  /** 过程项投影(P1-D 事件分类学):['run-items', runId]。 */
  runItems: (runId: string) => ['run-items', runId] as const,
  /** 任务清单投影:['run-todos', runId]。 */
  runTodos: (runId: string) => ['run-todos', runId] as const,
  /** 子代理列表(P1-E):['run-subagents', runId]。 */
  runSubagents: (runId: string) => ['run-subagents', runId] as const,
  /** run 用量汇总(P1-E):['run-usage', runId]。 */
  runUsage: (runId: string) => ['run-usage', runId] as const,
  /** run 评分(P2 eval/scores):['run-scores', runId]。 */
  runScores: (runId: string) => ['run-scores', runId] as const,
  runArtifacts: (runId: string) => ['run-artifacts', runId] as const,
  /** 图检查点列表(P1-C):['run-checkpoints', runId];rewind/fork 后失效。 */
  runCheckpoints: (runId: string) => ['run-checkpoints', runId] as const,
  /** 回退前的外部副作用台账(S5):['run-side-effects', runId];回退弹窗打开时取。 */
  runSideEffects: (runId: string) => ['run-side-effects', runId] as const,
  runArtifactPreview: (runId: string, previewId: string | null | undefined) =>
    ['run-artifact-preview', runId, previewId] as const,

  /**
   * 会话域。
   * - conversations:['conversations'] 列表前缀(invalidateQueries 前缀匹配命中
   *   ['conversations', ...] 全部变体;useQuery 可在其后追加过滤维度,如
   *   ['conversations', 'all', showArchived, query] / ['conversations', workspaceId]);
   * - conversationPrefix:['conversation'] 详情前缀(命中 ['conversation', id]);
   * - conversation:单条会话详情键 ['conversation', id]。
   */
  conversations: ['conversations'] as const,
  conversationPrefix: ['conversation'] as const,
  conversation: (id: string) => ['conversation', id] as const,
  conversationMessages: (conversationId: string) =>
    ['conversation-messages', conversationId] as const,
  /** 会话级统计聚合(SSE stats 帧到达后失效重取)。 */
  conversationStats: (conversationId: string) =>
    ['conversation-stats', conversationId] as const,
  conversationAttachments: (conversationId: string) =>
    ['conversation-attachments', conversationId] as const,

  /**
   * 会话沙箱域(执行现场的「文件 / 终端」页签):
   * - conversationSandbox:['conversation-sandbox', conversationId] 会话对应沙箱;
   * - sandboxTree:['sandbox-tree', sandboxId, path, depth] 目录列表;
   * - sandboxFile:['sandbox-file', sandboxId, path] 文件内容;
   * - conversationToolCalls:['conversation-tool-calls', conversationId]
   *   会话级工具调用审计(服务端补丁与增删行数的来源)。
   */
  conversationSandbox: (conversationId: string) =>
    ['conversation-sandbox', conversationId] as const,
  conversationToolCalls: (conversationId: string) =>
    ['conversation-tool-calls', conversationId] as const,
  /** 单条工具调用审计(工具卡"查看完整结果")。 */
  conversationToolCall: (conversationId: string, toolCallId: string) =>
    ['conversation-tool-call', conversationId, toolCallId] as const,
  sandboxTree: (sandboxId: string, path: string, depth: number) =>
    ['sandbox-tree', sandboxId, path, depth] as const,
  sandboxFile: (sandboxId: string, path: string) =>
    ['sandbox-file', sandboxId, path] as const,

  /** 工作区域。 */
  workspaces: ['workspaces'] as const,
  defaultWorkspace: ['workspace', 'default'] as const,
  /** ['workspace-artifacts'] 前缀:invalidateQueries 命中各工作区维度的 ['workspace-artifacts', wsId]。 */
  workspaceArtifactsAll: ['workspace-artifacts'] as const,
  workspaceArtifacts: (workspaceId: string | null | undefined) =>
    ['workspace-artifacts', workspaceId] as const,
  workspaceArtifact: (artifactId: string | null | undefined) =>
    ['workspace-artifact', artifactId] as const,
  workspaceArtifactBlob: (artifactId: string | null | undefined) =>
    ['workspace-artifact-blob', artifactId] as const,
  workspaceArtifactPreview: (artifactId: string | null | undefined) =>
    ['workspace-artifact-preview', artifactId] as const,
  artifacts: ['artifacts'] as const,

  /** 账号域:当前账号资料与设备会话。 */
  authAccount: ['auth-account'] as const,
  accountMe: ['account-me'] as const,
  accountSessions: ['account-sessions'] as const,

  /** 工具审批策略域(P1-A):整表读/写共用同一键,PUT 成功后失效重取。 */
  approvalPolicies: ['approval-policies'] as const,

  /** 自动化 hooks 域(P1-B):列表键,创建/更新/删除/轮换后统一失效重取。 */
  hooks: ['hooks'] as const,

  /**
   * 站内通知域(P1-J):['notifications'] 列表键(含未读数)。
   * 已读/全部已读与 SSE 推送都按该前缀失效,落回服务端状态后重取。
   */
  notifications: ['notifications'] as const,

  /**
   * 管理台域(P0-7):列表键把过滤维度拼进键(维度变→自动重查);
   * adminAccounts / adminAuditLogs 是域级前缀键,写操作后统一失效。
   */
  adminAccounts: ['admin-accounts'] as const,
  adminAccountList: (
    query: string,
    status: string,
    limit: number,
    offset: number,
  ) => ['admin-accounts', 'list', query, status, limit, offset] as const,
  adminAuditLogs: ['admin-audit-logs'] as const,
  adminAuditLogList: (
    limit: number,
    offset: number,
    actorAccountId: string,
    action: string,
    targetId: string,
  ) =>
    [
      'admin-audit-logs',
      'list',
      limit,
      offset,
      actorAccountId,
      action,
      targetId,
    ] as const,
  /**
   * 成本看板(P1-K):按窗口天数分键(7/30/90),切换范围自然重查;
   * adminCostSummaries 是前缀键,写操作/权限变化时可整体失效。
   */
  adminCostSummaries: ['admin-cost-summary'] as const,
  adminCostSummary: (days: number) => ['admin-cost-summary', days] as const,

  /** 模型与用量域。 */
  models: ['models'] as const,
  /**
   * 对话可选模型目录(P1-G):`GET /api/v1/models` 的投影。
   * 与 legacy `models`(insightsApi 的 `/api/models`,响应形状不同)分开建键,
   * 避免两条 queryFn 共用同一缓存键互相覆盖。
   */
  chatModels: ['chat-models'] as const,
  usageSummary: ['usage-summary'] as const,
  usageQuota: ['usage-quota'] as const,
  apiKeys: ['api-keys'] as const,

  /** 知识库域。 */
  knowledgeDocuments: ['knowledge-documents'] as const,

  /**
   * 记忆域:memories 是域级前缀键(命中列表/统计/检索),写操作后统一失效;
   * 列表与检索把过滤维度拼进键,维度变化自然重查。
   */
  memories: ['memories'] as const,
  memoryList: (
    kind?: string,
    workspaceId?: string,
    sourceType?: string,
    includeInvalid?: boolean,
  ) =>
    [
      'memories',
      'list',
      kind ?? '',
      workspaceId ?? '',
      sourceType ?? '',
      includeInvalid ? 'invalid' : '',
    ] as const,
  memoryStats: ['memories', 'stats'] as const,
  memoryReviews: ['memories', 'reviews'] as const,
  memorySearch: (query: string, kind?: string, workspaceId?: string) =>
    ['memories', 'search', query, kind ?? '', workspaceId ?? ''] as const,

  /** 连接器域:provider 目录 / 连接列表 / 单连接详情。 */
  connectorProviders: ['connector-providers'] as const,
  connectorConnections: ['connector-connections'] as const,
  connectorConnection: (id: string | null | undefined) =>
    ['connector-connection', id] as const,
  /** Git 仓库/分支目录:按 provider / repository 维度缓存。 */
  gitRepositories: (provider: string) =>
    ['git-repositories', provider] as const,
  gitBranches: (provider: string, repository: string) =>
    ['git-branches', provider, repository] as const,

  /** MCP / Skills 域。 */
  mcpServers: ['mcp-servers'] as const,
  /** MCP 预设目录(连接器页的一键接入清单)。 */
  mcpPresets: ['mcp-presets'] as const,
  skills: ['skills'] as const,
  skillPackages: ['skill-packages'] as const,
  oauthClient: (clientId: string) => ['oauth-client', clientId] as const,
  oauthAuthorizations: ['oauth-authorizations'] as const,
  byok: ['byok'] as const,

  /** outbox 事件队列域:['outbox-events', status?] / ['outbox-stats']。 */
  outboxEvents: (status?: string) =>
    status === undefined
      ? (['outbox-events'] as const)
      : (['outbox-events', status] as const),
  outboxStats: ['outbox-stats'] as const,

  /** 评测域:['evals'] 运行索引 / ['eval-run', id] 运行详情。 */
  evals: ['evals'] as const,
  evalRun: (runId: string | null | undefined) => ['eval-run', runId] as const,
  evalRunSummary: (runId: string) => ['eval-run-summary', runId] as const,
  evalRunCases: (runId: string, suite: string, status: string, page: number) =>
    ['eval-run-cases', runId, suite, status, page] as const,
  evalRunCase: (runId: string, suite: string, caseId: string) =>
    ['eval-run-case', runId, suite, caseId] as const,
  /** 两次运行的用例级对比;键随 base/candidate 变化自然重查。 */
  evalCompare: (base: string, candidate: string) =>
    ['eval-compare', base, candidate] as const,
  /** 数据集只读目录:["eval-datasets"] 清单 / ["eval-dataset", name] 详情。 */
  evalDatasets: ['eval-datasets'] as const,
  evalDataset: (name: string) => ['eval-dataset', name] as const,
  /** 已批准基线清单(门禁页)。 */
  evalBaselines: ['eval-baselines'] as const,

  /** 自动化任务域(P0-2):列表前缀 / 详情 / 触发历史。 */
  automations: ['automations'] as const,
  automation: (id: string) => ['automation', id] as const,
  automationOccurrences: (id: string) =>
    ['automation-occurrences', id] as const,
} as const;
