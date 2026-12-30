import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/lib/http';
import { workspaceApi } from '@/lib/workspace-api';

import { ChangesPage } from './changes';

vi.mock('@/lib/workspace-api', () => ({
  workspaceApi: {
    defaultWorkspace: vi.fn(),
    workspaces: vi.fn(),
    createWorkspace: vi.fn(),
    artifacts: vi.fn(),
    artifact: vi.fn(),
    downloadArtifact: vi.fn(),
    previewArtifact: vi.fn(),
    packageArtifacts: vi.fn(),
    removeArtifact: vi.fn(),
  },
}));

const workspace = {
  id: 'w1',
  name: '默认工作区',
  description: null,
  status: 'active',
  created_at: '2026-10-13T08:00:00+00:00',
};

const diffArtifact = {
  id: 'a1',
  workspace_id: 'w1',
  run_id: 'run-1234',
  kind: 'diff',
  title: 'src/middleware/session-guard.ts',
  storage: 'filesystem',
  size_bytes: 140,
  created_at: '2026-10-13T10:00:00+00:00',
};

const markdownArtifact = {
  ...diffArtifact,
  id: 'a2',
  kind: 'markdown',
  title: '周报.md',
  size_bytes: 48,
};

function renderPage() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <ChangesPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(workspaceApi.defaultWorkspace).mockResolvedValue(workspace);
  vi.mocked(workspaceApi.artifacts).mockResolvedValue([]);
});

describe('ChangesPage', () => {
  it('没有产物时给设计过的空态与入口', async () => {
    renderPage();

    expect(await screen.findByText('还没有产物。')).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: '去工作台发起任务' }),
    ).toHaveAttribute('href', '/');
  });

  it('列出产物,并对 diff 正文渲染增删统计', async () => {
    vi.mocked(workspaceApi.artifacts).mockResolvedValue([
      diffArtifact,
      markdownArtifact,
    ]);
    vi.mocked(workspaceApi.artifact).mockResolvedValue({
      ...diffArtifact,
      content: [
        '@@ -1,2 +1,2 @@',
        '- const a = 1;',
        '+ const a = resolve();',
        '  return a;',
      ].join('\n'),
    });
    renderPage();

    expect(
      (await screen.findAllByText('src/middleware/session-guard.ts')).length,
    ).toBeGreaterThan(0);
    expect(screen.getByText('周报.md')).toBeInTheDocument();
    expect(await screen.findByText('+1')).toBeInTheDocument();
    expect(screen.getByText('-1')).toBeInTheDocument();
    expect(screen.getByText('+ const a = resolve();')).toBeInTheDocument();
  });

  it('列表展示后端文件名与 MIME,下载走二进制端点', async () => {
    const fileArtifact = {
      ...markdownArtifact,
      id: 'a3',
      kind: 'file',
      title: '周报',
      filename: 'weekly-report.md',
      content_type: 'text/markdown',
    };
    vi.mocked(workspaceApi.artifacts).mockResolvedValue([
      diffArtifact,
      fileArtifact,
    ]);
    vi.mocked(workspaceApi.artifact).mockResolvedValue({
      ...diffArtifact,
      content: '@@ -1 +1 @@\n- const a = 1;\n+ const a = 2;',
    });
    const blob = new Blob(['# 周报'], { type: 'text/markdown' });
    vi.mocked(workspaceApi.downloadArtifact).mockResolvedValue(blob);
    const createObjectURL = vi
      .spyOn(URL, 'createObjectURL')
      .mockReturnValue('blob:mock');
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    renderPage();

    expect(await screen.findByText('weekly-report.md')).toBeInTheDocument();
    expect(screen.getByText(/text\/markdown/)).toBeInTheDocument();

    screen.getByRole('button', { name: '下载产物' }).click();
    await vi.waitFor(() =>
      expect(workspaceApi.downloadArtifact).toHaveBeenCalledWith('a1'),
    );
    expect(createObjectURL).toHaveBeenCalled();
  });

  it('未登录时提示先去登录', async () => {
    vi.mocked(workspaceApi.artifacts).mockRejectedValue(
      new ApiError(401, 'auth.token_missing', '缺少 Bearer token'),
    );
    renderPage();

    expect(await screen.findByText(/未登录或令牌已失效/)).toBeInTheDocument();
  });

  it('Office 产物走服务端预览并用沙箱 iframe 渲染', async () => {
    const docx = {
      ...markdownArtifact,
      id: 'd1',
      kind: 'document',
      title: '季度报告',
      filename: '季度报告.docx',
      content_type:
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
      source: 'sandbox',
    };
    vi.mocked(workspaceApi.artifacts).mockResolvedValue([docx]);
    vi.mocked(workspaceApi.previewArtifact).mockResolvedValue(
      new Blob(['<html><body>季度报告</body></html>'], { type: 'text/html' }),
    );
    vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:preview');
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
    renderPage();

    const frame = await screen.findByTitle('季度报告');
    expect(workspaceApi.previewArtifact).toHaveBeenCalledWith('d1');
    expect(frame).toHaveAttribute('src', 'blob:preview');
    expect(frame).toHaveAttribute('sandbox', '');
    expect(screen.getAllByText(/sandbox/).length).toBeGreaterThan(0);
  });

  it('勾选多个产物后打包下载 zip', async () => {
    vi.mocked(workspaceApi.artifacts).mockResolvedValue([
      diffArtifact,
      markdownArtifact,
    ]);
    vi.mocked(workspaceApi.artifact).mockResolvedValue({
      ...diffArtifact,
      content: '@@ -1 +1 @@\n- a\n+ b',
    });
    vi.mocked(workspaceApi.packageArtifacts).mockResolvedValue(
      new Blob(['zip'], { type: 'application/zip' }),
    );
    vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:zip');
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    renderPage();

    await screen.findByText('周报.md');
    screen.getByLabelText('选择 src/middleware/session-guard.ts').click();
    screen.getByLabelText('选择 周报.md').click();
    const button = screen.getByRole('button', { name: /打包下载\(2\)/ });
    expect(button).toBeEnabled();
    button.click();

    await vi.waitFor(() =>
      expect(workspaceApi.packageArtifacts).toHaveBeenCalledWith(['a1', 'a2']),
    );
  });
});
