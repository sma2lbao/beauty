/**
 * Git 仓库/分支选择数据层:经 API 网关转发到 connector-service 的
 * `/v1/connectors/{provider}/repositories*`(公开只读目录,账号隔离)。
 */
import { createHttpClient } from '@/lib/http';

export type GitRepository = {
  full_name: string;
  default_branch: string;
  private: boolean;
  description?: string | null;
};

/** Git 仓库绑定:provider + owner/name + 可选 ref(branch/tag/commit/pull:n)。 */
export type RepoRef = {
  provider: string;
  repository: string;
  ref?: string | null;
  path?: string;
};

export type GitBranch = {
  name: string;
  commit?: string | null;
};

const http = createHttpClient('/api/connector');

type RepositoryList = { repositories?: GitRepository[] };
type BranchList = { branches?: GitBranch[] };

export const gitRepoApi = {
  listRepositories: async (
    provider = 'github',
    q?: string,
  ): Promise<GitRepository[]> => {
    const query = q ? `?q=${encodeURIComponent(q)}` : '';
    const data = await http.request<RepositoryList>(
      `/connectors/${encodeURIComponent(provider)}/repositories${query}`,
    );
    return data.repositories ?? [];
  },
  listBranches: async (
    repository: string,
    provider = 'github',
    q?: string,
  ): Promise<GitBranch[]> => {
    const [owner, name] = repository.split('/');
    const path = `/connectors/${encodeURIComponent(provider)}/repositories/${encodeURIComponent(owner)}/${encodeURIComponent(name)}/branches`;
    const query = q ? `?q=${encodeURIComponent(q)}` : '';
    const data = await http.request<BranchList>(`${path}${query}`);
    return data.branches ?? [];
  },
};
