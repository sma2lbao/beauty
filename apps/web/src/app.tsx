import { lazy, Suspense } from 'react';
import { Outlet, Route, Routes } from 'react-router';

import { AuthGuard } from '@/components/auth-guard';
import { ConsoleLayout } from '@/components/console/console-layout';
import { ErrorBoundary } from '@/components/error-boundary';
import { ExternalRedirect } from '@/components/external-redirect';
import { SiteLayout } from '@/components/layout/site-layout';
import { RouteFallback } from '@/components/route-fallback';
import { siteUrl } from '@/lib/site-links';
import { AboutPage } from '@/pages/about';
import { LoginPage } from '@/pages/login';
import { NotFoundPage } from '@/pages/not-found';
import { OAuthAuthorizePage } from '@/pages/oauth-authorize';

/**
 * 控制台内页按路由懒加载:入口只含骨架、登录页与官网小页,
 * 各页面各自成 chunk,首屏不再下载全部 15 页。
 */
const ChatPage = lazy(() =>
  import('@/pages/chat').then((module) => ({ default: module.ChatPage })),
);
const RunsPage = lazy(() =>
  import('@/pages/runs').then((module) => ({ default: module.RunsPage })),
);
const AutomationsPage = lazy(() =>
  import('@/pages/automations').then((module) => ({
    default: module.AutomationsPage,
  })),
);
const ChangesPage = lazy(() =>
  import('@/pages/changes').then((module) => ({ default: module.ChangesPage })),
);
const EvalsPage = lazy(() =>
  import('@/pages/evals').then((module) => ({ default: module.EvalsPage })),
);
const EvalRunPage = lazy(() =>
  import('@/pages/eval-run').then((module) => ({
    default: module.EvalRunPage,
  })),
);
const EvalComparePage = lazy(() =>
  import('@/pages/eval-compare').then((module) => ({
    default: module.EvalComparePage,
  })),
);
const EvalDatasetsPage = lazy(() =>
  import('@/pages/eval-datasets').then((module) => ({
    default: module.EvalDatasetsPage,
  })),
);
const EvalGatesPage = lazy(() =>
  import('@/pages/eval-gates').then((module) => ({
    default: module.EvalGatesPage,
  })),
);
const McpPage = lazy(() =>
  import('@/pages/mcp').then((module) => ({ default: module.McpPage })),
);
const KnowledgePage = lazy(() =>
  import('@/pages/knowledge').then((module) => ({
    default: module.KnowledgePage,
  })),
);
const MemoryPage = lazy(() =>
  import('@/pages/memory').then((module) => ({ default: module.MemoryPage })),
);
const SettingsPage = lazy(() =>
  import('@/pages/settings').then((module) => ({
    default: module.SettingsPage,
  })),
);
const SkillsPage = lazy(() =>
  import('@/pages/skills').then((module) => ({ default: module.SkillsPage })),
);
const UsagePage = lazy(() =>
  import('@/pages/usage').then((module) => ({ default: module.UsagePage })),
);
const WorkspacePage = lazy(() =>
  import('@/pages/workspace').then((module) => ({
    default: module.WorkspacePage,
  })),
);
const OutboxPage = lazy(() =>
  import('@/pages/outbox').then((module) => ({ default: module.OutboxPage })),
);
const ConnectorsPage = lazy(() =>
  import('@/pages/connectors').then((module) => ({
    default: module.ConnectorsPage,
  })),
);
const AdminPage = lazy(() =>
  import('@/pages/admin').then((module) => ({ default: module.AdminPage })),
);

export function App() {
  return (
    // 渲染异常只替换出错区域,控制台外壳(侧栏/顶栏)保留
    <ErrorBoundary>
      <Routes>
        {/* 公开页:登录/官网/关于 */}
        <Route path="login" element={<LoginPage />} />
        {/* 官网已迁到 apps/site;旧深链兼容跳转,不再维护第二份 Landing */}
        <Route
          path="landing"
          element={<ExternalRedirect to={siteUrl('/')} />}
        />
        <Route element={<SiteLayout />}>
          <Route path="about" element={<AboutPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Route>

        {/* OAuth 2.1 授权页:登录门 + 独立布局 */}
        <Route element={<AuthGuard />}>
          <Route path="oauth/authorize" element={<OAuthAuthorizePage />} />
        </Route>

        {/* 控制台:登录门(§10)+ 侧边栏骨架 */}
        <Route element={<ConsoleLayout />}>
          <Route element={<AuthGuard />}>
            {/* Suspense 放在骨架内层:切页时侧栏/顶栏保持,仅主区域出骨架 */}
            <Route
              element={
                <Suspense fallback={<RouteFallback />}>
                  <Outlet />
                </Suspense>
              }
            >
              <Route index element={<ChatPage />} />
              <Route path="runs" element={<RunsPage />} />
              <Route path="automations" element={<AutomationsPage />} />
              <Route path="changes" element={<ChangesPage />} />
              <Route path="evals" element={<EvalsPage />} />
              <Route path="evals/compare" element={<EvalComparePage />} />
              <Route path="evals/datasets" element={<EvalDatasetsPage />} />
              <Route path="evals/gates" element={<EvalGatesPage />} />
              <Route path="evals/runs/:runId" element={<EvalRunPage />} />
              {/* MCP 入口已并入「连接器」页;这条路由保留给旧书签与 OAuth 兜底回跳 */}
              <Route path="mcp" element={<McpPage />} />
              <Route path="connectors" element={<ConnectorsPage />} />
              <Route path="knowledge" element={<KnowledgePage />} />
              <Route path="memory" element={<MemoryPage />} />
              <Route path="settings" element={<SettingsPage />} />
              <Route path="skills" element={<SkillsPage />} />
              <Route path="usage" element={<UsagePage />} />
              <Route path="workspace" element={<WorkspacePage />} />
              <Route path="outbox" element={<OutboxPage />} />
              {/* 管理台入口在导航里按 me.role 过滤;非管理员直达由页面内闸门兜底 */}
              <Route path="admin" element={<AdminPage />} />
            </Route>
          </Route>
        </Route>
      </Routes>
    </ErrorBoundary>
  );
}
