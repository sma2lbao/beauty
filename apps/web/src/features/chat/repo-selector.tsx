import { useQuery } from '@tanstack/react-query';
import { GitBranch } from 'lucide-react';
import { Link } from 'react-router';

import { gitRepoApi, type RepoRef } from '@/lib/git-repo-api';
import { queryKeys } from '@/lib/query-keys';

const SELECT_CLASS =
  'h-[22px] max-w-[150px] rounded-[5px] border border-transparent bg-ha-panel-2 px-1.5 font-mono text-[11px] font-medium text-ha-muted outline-none hover:text-ha-text-2 focus:border-ha-accent disabled:opacity-50';

type RepoSelectorProps = {
  repoRef: RepoRef | null;
  onChange: (repo: RepoRef | null) => void;
  /** 已有会话的仓库绑定由服务端冻结:只展示,不提供切换。 */
  locked: boolean;
  githubConnected: boolean;
};

/**
 * 输入区的仓库/分支选择器。
 * - 新会话:从 GitHub 连接可访问的仓库里选,再选分支;建会话时随 repo_ref 落库。
 * - 已有会话:只读展示绑定的仓库与 ref(仓库内容已 checkout 到沙箱)。
 * - 未连接 GitHub:给一个去连接器页的入口。
 */
export function RepoSelector({
  repoRef,
  onChange,
  locked,
  githubConnected,
}: RepoSelectorProps) {
  const repository = repoRef?.repository ?? '';
  const repositoriesQuery = useQuery({
    queryKey: queryKeys.gitRepositories('github'),
    queryFn: () => gitRepoApi.listRepositories('github'),
    enabled: githubConnected && !locked,
    retry: false,
    staleTime: 60_000,
  });
  const branchesQuery = useQuery({
    queryKey: queryKeys.gitBranches('github', repository),
    queryFn: () => gitRepoApi.listBranches(repository, 'github'),
    enabled: githubConnected && !locked && Boolean(repository),
    retry: false,
    staleTime: 60_000,
  });

  if (locked) {
    if (!repoRef?.repository) return null;
    const label = repoRef.ref
      ? `${repoRef.repository}@${repoRef.ref}`
      : repoRef.repository;
    return (
      <span
        data-testid="chat-repo-bound"
        title={`会话绑定的仓库与分支：${label}`}
        className="inline-flex h-[22px] max-w-[220px] items-center gap-1 rounded-[5px] border border-ha-border bg-ha-panel-2 px-1.5 font-mono text-[11px] text-ha-muted"
      >
        <GitBranch className="h-3 w-3 shrink-0" />
        <span className="truncate">{label}</span>
      </span>
    );
  }
  if (!githubConnected) {
    return (
      <Link
        to="/connectors"
        title="连接 GitHub 后可在新会话中绑定仓库与分支"
        className="inline-flex h-[22px] items-center gap-1 rounded-[5px] border border-ha-border bg-ha-panel-2 px-1.5 font-mono text-[11px] text-ha-muted hover:text-ha-text-2"
      >
        <GitBranch className="h-3 w-3" />
        绑定仓库
      </Link>
    );
  }

  const repositories = repositoriesQuery.data ?? [];
  const branches = branchesQuery.data ?? [];
  const selectedRepo = repositories.find(
    (item) => item.full_name === repository,
  );
  return (
    <div className="flex min-w-0 items-center gap-1.5">
      <label
        htmlFor="chat-repo"
        className="font-mono text-[11px] text-ha-faint"
      >
        仓库
      </label>
      <select
        id="chat-repo"
        data-testid="chat-repo-select"
        aria-label="选择仓库"
        title="新会话要拉取的 GitHub 仓库"
        value={repository}
        disabled={repositoriesQuery.isPending}
        onChange={(event) => {
          const value = event.target.value;
          if (!value) {
            onChange(null);
            return;
          }
          const repo = repositories.find((item) => item.full_name === value);
          onChange({
            provider: 'github',
            repository: value,
            ref: repo?.default_branch || undefined,
          });
        }}
        className={SELECT_CLASS}
      >
        <option value="">不绑定仓库</option>
        {repositories.map((repo) => (
          <option key={repo.full_name} value={repo.full_name}>
            {repo.full_name}
          </option>
        ))}
        {repository && !selectedRepo ? (
          <option value={repository}>{repository}</option>
        ) : null}
      </select>
      {repository ? (
        <>
          <label
            htmlFor="chat-branch"
            className="font-mono text-[11px] text-ha-faint"
          >
            分支
          </label>
          <select
            id="chat-branch"
            data-testid="chat-branch-select"
            aria-label="选择分支"
            title="仓库拉取的分支"
            value={repoRef?.ref ?? ''}
            disabled={branchesQuery.isPending}
            onChange={(event) =>
              onChange({
                provider: repoRef?.provider ?? 'github',
                repository,
                ref: event.target.value || undefined,
              })
            }
            className={SELECT_CLASS}
          >
            {!repoRef?.ref ? (
              <option value="">
                默认分支
                {selectedRepo ? `（${selectedRepo.default_branch}）` : ''}
              </option>
            ) : null}
            {branches.map((branch) => (
              <option key={branch.name} value={branch.name}>
                {branch.name}
              </option>
            ))}
            {repoRef?.ref &&
            !branches.some((branch) => branch.name === repoRef.ref) ? (
              <option value={repoRef.ref}>{repoRef.ref}</option>
            ) : null}
          </select>
        </>
      ) : null}
      {repositoriesQuery.isError ? (
        <span role="alert" className="font-mono text-[11px] text-ha-danger">
          仓库加载失败
        </span>
      ) : null}
      {branchesQuery.isError ? (
        <span role="alert" className="font-mono text-[11px] text-ha-danger">
          分支加载失败
        </span>
      ) : null}
    </div>
  );
}
