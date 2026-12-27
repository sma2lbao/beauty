# 沙箱 Git 仓库拉取契约

> 状态：**v2 已落地（2026-12-24）**。仓库拉取在**沙箱内**执行（沙箱镜像自带 git +
> 工具链）；connector 签发的短时只读凭据只经 exec 进程环境变量瞬态传给 git。
> 控制面不再运行 git；`snapshot_mirror_enabled=true` 的宿主机 mirror/bundle 路径仅
> 保留给本地与测试（生产显式关闭）。

关联：[sandbox-egress.md](./sandbox-egress.md)、[workspace-deliverables.md](./workspace-deliverables.md)。

## 1. 目标与非目标

**目标**：

- 会话/任务绑定 GitHub 仓库与 ref（branch / tag / commit / `pull:<n>`），
  解析为不可变 commit 后拉入沙箱。
- 长期凭据只在控制面/connector 使用；沙箱只拿短时只读 token 做一次 fetch。
- 仓库准备在沙箱内完成：沙箱网络为 `allowlist`，默认只放行
  `github.com` / `codeload.github.com` 的 443（经 sandboxd egress proxy）。
- 快照重建后自动恢复（bundle 或重新 fetch）。
- 显式 `sync` 才更新提交；dirty 工作树默认拒绝覆盖。

**非目标（v1）**：

- 不向沙箱下发长期凭据；不支持沙箱内 `git push` 直连远端。
- 不自动执行仓库内 setup 命令、不自动安装依赖。
- 默认不递归 submodule、不拉取 LFS；只记录并告警。
- 不接受任意 Git URL、SSH、`file://` 或 `ext::`。

## 2. 不变量

1. 长期凭据不进沙箱；connector 签发的短时只读 token 只出现在 git 子进程的
   环境变量（瞬态），不落文件、`.git/config`、remote URL、argv、快照或审计。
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

1. orchestrator 在 run 中冻结 `repo_ref`，prepare 节点在 plan 之前调用 workspace
   绑定接口；检出结果（path/branch/resolved_commit/status）写入图状态
   `repo_checkout`，随后 plan/execute/verify/deliver 的提示词都注入该预检出状态。
2. workspace 调 connector 内部租约；connector 校验账号权限并把 ref 解析为 commit。
3. workspace 在沙箱内执行 `git init` / `git remote add origin <无凭据 URL>` /
   `git fetch` / `git checkout`；fetch 用 `git -c credential.helper=...` 从 exec
   环境变量读取短时 token，**凭据不写文件、不进 remote URL 或 argv**。
4. 沙箱镜像必须自带 `git`（生产默认 `krccr.ccs.tencentyun.com/beauty/sandbox:1`，见
   `deploy/docker/sandbox.Dockerfile`）；沙箱网络默认 `allowlist` 放行 GitHub 443。
   控制面镜像不需要 git；`snapshot_mirror_enabled=false` 时控制面不触碰任何 git 命令。
5. 记录 `scope_git_repos` 与 `sandbox.git.checkout` 审计，再进入 baseline；
   执行顺序为 `ensure → 仓库就绪 → baseline → plan → execute`。

当 `repo_ref.path=/workspace` 时，仓库已检出到工作区根目录，验收对象是
`/workspace` 本身（有效 Git 仓库、分支与 commit 匹配）；plan/verify 会把
「存在 `<repo>` 子目录」这类验收项归一为标准仓库验收，避免模型重复 clone。

`sync` 复用同一路径；有未提交修改时拒绝覆盖。`PUT` 失败会让 prepare 失败，不用空
工作区继续执行。

## 5. 凭据与安全

- 沙箱内 git 子进程用 credential helper + 环境变量临时提供凭据，token 不拼进 URL/argv。
- 带凭据地址必须 HTTPS；`remote_url` 不得含 userinfo，校验私网/回环。
- 沙箱默认网络为 `allowlist`，只放行配置的 GitHub 域名（443）；依赖安装/测试联网
  需单独扩展 egress 策略。
- 仓库内容按不可信输入处理：不递归 submodule、不执行 hooks、默认不拉 LFS。

## 6. 错误码

| 错误码                                                       | 场景                             |
| ------------------------------------------------------------ | -------------------------------- |
| `connector.connection_missing`                               | 未连接 GitHub 或连接不可用       |
| `connector.repository_not_found` / `connector.ref_not_found` | 仓库或 ref 不存在                |
| `workspace.repo_path_conflict`                               | 目标路径已有非仓库内容           |
| `workspace.repo_dirty`                                       | dirty 工作树阻止覆盖             |
| `workspace.repo_too_large`                                   | bundle 超过上限                  |
| `workspace.repo_fetch_failed`                                | 沙箱内 git fetch 失败(网络/凭据) |
| `workspace.repo_checkout_failed`                             | 沙箱内 init/checkout 失败        |

## 7. 快照与恢复

- `git_overlay` 快照补充 `provider`、`repository`、`requested_ref`、`resolved_commit`。
- 沙箱重建时先恢复快照（对象存储 bundle 或沙箱内远端 clone），再由
  `reconcile_scope_repos` 检查 HEAD；不匹配则重新租约并在沙箱内 fetch 绑定 commit。
- 失败只记 `workspace.restore_partial` / `reconcile` 告警；显式 repo 的 prepare
  仍会失败，不静默降级为空工作区。

## 8. 残余风险

- 沙箱内直接 fetch 不受 `git_bundle_max_bytes` 限制；快照 bundle 仍受该上限约束。
- submodule / LFS 默认不恢复，需在后续版本用宿主机凭据代理补齐。
- 尚未实现沙箱侧 push / PR 发布；后续走控制面 publish，不把真实 token 交给沙箱。
