# 沙箱 Git 仓库拉取契约

> 状态：**v1 已落地（2026-12-23）**。控制面 mirror 拉取 → git bundle → 沙箱本地
> clone/checkout；真实凭据不进入沙箱。

关联：[sandbox-egress.md](./sandbox-egress.md)、[workspace-deliverables.md](./workspace-deliverables.md)。

## 1. 目标与非目标

**目标**：

- 会话/任务绑定 GitHub 仓库与 ref（branch / tag / commit / `pull:<n>`），
  解析为不可变 commit 后拉入沙箱。
- 私有仓凭据只在控制面使用；沙箱只收无凭据 remote 与 git bundle。
- 沙箱默认 `network=deny` 也能完成仓库准备，快照重建后自动恢复。
- 显式 `sync` 才更新提交；dirty 工作树默认拒绝覆盖。

**非目标（v1）**：

- 不支持沙箱内 `git pull` / `git push` 直连远端，不向沙箱下发令牌。
- 不自动执行仓库内 setup 命令、不自动安装依赖。
- 默认不递归 submodule、不拉取 LFS；只记录并告警。
- 不接受任意 Git URL、SSH、`file://` 或 `ext::`。

## 2. 不变量

1. 真实凭据不进沙箱文件、环境变量、进程参数、`.git/config`、快照或审计。
2. 仓库地址由 connector 按 provider 与仓库身份解析，客户端不能传任意 remote。
3. 绑定保存不可变 `resolved_commit`；同一 commit 重复 checkout 幂等。
4. dirty 工作树不得被自动覆盖，冲突返回 `workspace.repo_dirty`。
5. 执行顺序固定为 `ensure → 仓库就绪 → baseline → execute`。

## 3. API

- `PUT /v1/git-repos`：按 `(scope_key, path)` 幂等绑定并 checkout。
- `POST /v1/git-repos:sync`：显式解析新 ref 并更新；dirty 时 409。
- `GET /v1/git-repos?scope_key=`：列出作用域仓库绑定。
- `POST /v1/internal/git/lease`（connector 内部）：解析仓库/ref 并返回短时只读凭据，
  只允许内部鉴权调用。
- `GET /v1/connectors/{provider}/repositories`（connector 公开面）：列出当前连接
  可访问的仓库，供 Web 仓库选择器使用；`q` 按仓库名/描述过滤。
- `GET /v1/connectors/{provider}/repositories/{owner}/{repo}/branches`（connector
  公开面）：列出仓库分支，供 Web 分支选择器使用；`q` 按分支名过滤。

请求字段：`scope_key`、`provider`、`repository`、`ref`、`path`（默认 `/workspace`）、
可选 `workspace_id`。响应包含 `resolved_commit`、`branch`、`base_commit`、`status`。

## 4. 流程

1. orchestrator 在 run 中冻结 `repo_ref`，prepare 节点调用 workspace 绑定接口。
2. workspace 调 connector 内部租约；connector 校验账号权限并把 ref 解析为 commit。
3. workspace 宿主机 bare mirror fetch（`GIT_ASKPASS` 临时提供凭据），导出 git bundle。
4. bundle 写入沙箱 `/workspace/.beauty-checkout-*.bundle`，沙箱内 `git init/fetch/checkout`；
   设置无凭据 origin，禁用 hooks，删除临时 bundle。
5. 记录 `scope_git_repos` 与 `sandbox.git.checkout` 审计，再进入 baseline。

`sync` 复用同一路径；有未提交修改时拒绝覆盖。`PUT` 失败会让 prepare 失败，不用空
工作区继续执行。

## 5. 凭据与安全

- 宿主机 Git 子进程用 `GIT_ASKPASS` + 环境变量临时提供凭据，token 不拼进 URL/argv。
- 带凭据地址必须 HTTPS；`remote_url` 不得含 userinfo，宿主 mirror 校验私网/回环。
- 沙箱默认不因此放开网络；依赖安装/测试联网需单独的 egress 策略。
- 仓库内容按不可信输入处理：不递归 submodule、不执行 hooks、默认不拉 LFS。

## 6. 错误码

| 错误码                                                       | 场景                       |
| ------------------------------------------------------------ | -------------------------- |
| `connector.connection_missing`                               | 未连接 GitHub 或连接不可用 |
| `connector.repository_not_found` / `connector.ref_not_found` | 仓库或 ref 不存在          |
| `workspace.repo_path_conflict`                               | 目标路径已有非仓库内容     |
| `workspace.repo_dirty`                                       | dirty 工作树阻止覆盖       |
| `workspace.repo_too_large`                                   | bundle 超过上限            |
| `workspace.repo_fetch_failed`                                | 宿主机 mirror 拉取失败     |
| `workspace.repo_checkout_failed`                             | 沙箱内导入/checkout 失败   |

## 7. 快照与恢复

- `git_overlay` 快照补充 `provider`、`repository`、`requested_ref`、`resolved_commit`。
- 沙箱重建时先恢复快照，再由 `reconcile_scope_repos` 检查 HEAD；不匹配则重新从
  mirror 拉取绑定 commit（仍不向沙箱放凭据）。
- 失败只记 `workspace.restore_partial` / `reconcile` 告警；显式 repo 的 prepare
  仍会失败，不静默降级为空工作区。

## 8. 残余风险

- 大仓 bundle 受 `git_bundle_max_bytes` 限制；尚未实现分块流式传输。
- submodule / LFS 默认不恢复，需在后续版本用宿主机凭据代理补齐。
- 尚未实现沙箱侧 push / PR 发布；后续走控制面 publish，不把真实 token 交给沙箱。
