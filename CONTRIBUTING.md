# 参与贡献

本仓库是 Nx 管理的 polyglot monorepo(JS/TS + Python)。开始前请先读
[AGENTS.md](./AGENTS.md) 的环境要求、常用命令与关键机制;本文只列贡献流程与
不可协商的工程规范。

## 1. 环境与依赖

```sh
npm install                      # Node >= 22.22.2
npx nx run common:sync           # 全仓共享 .venv(Python 3.12 / uv)
npm run hooks:install            # 启用 .githooks(提交时格式化暂存文件 + 校验提交信息)
```

`npm install` 会自动执行 `prepare`,因此新克隆的仓库通常已启用 hooks。
受限环境请使用仓库本地缓存:

```sh
npm_config_cache="$PWD/.npm-cache" npm install
export UV_CACHE_DIR="$PWD/.uv-cache" UV_PYTHON_INSTALL_DIR="$PWD/.uv-python"
```

## 2. 提交规范

提交信息必须符合 [Conventional Commits](./.github/COMMIT_CONVENTION.md):

```
<type>(<scope>): <subject>
```

- 一个提交只做一件事,重构不混入功能/缺陷修复;
- 破坏性变更用 `!` 标记,并在正文写迁移说明;
- `uv.lock` / `package-lock.json` 只随包管理命令更新,禁止手改;
- 生成的文档(`docs/reference/`)由 `python scripts/gen-docs.py` 刷新,禁止手改。

提交时 `.githooks/commit-msg` 会校验格式,`pre-commit` 会格式化暂存文件;
CI 会再次校验 PR 标题。

## 3. 代码规范

### TypeScript / React

- 严格模式、ESM、`nodenext` 解析;格式由 Prettier 负责,ESLint 只管质量。
- 分层:`pages/` 只组装,`features/<domain>/` 承载业务,`lib/` 是最底层;
  `features` 不得反向 import `pages`,`lib` 不得 import `pages`/`components`。
- 单文件体量上限:apps/web 源码 400 行、测试 700 行(ESLint `max-lines` 强制);其余 React 项目暂按 1400 行 warn 档，逐批收紧。
- 公共组件/工具优先放 `packages/design` 或 `lib/`,不在页面里复制。

### Python

- 目标版本 3.12,统一 `ruff` lint + format,line-length 88;
  lint/format 配置唯一真源是根 `pyproject.toml`,新项目不再重复声明。
- 事务边界只由 `session_scope`(HTTP)或 `UnitOfWork`(脚本/worker)负责,
  仓储不提交。
- 跨服务事件走 outbox,消费方必须按事件 id 幂等去重。
- 迁移必须与模型一起提交;改表后在服务目录跑 `uv run alembic check`。

## 4. 测试

- 测试必须自足、零网络;外部依赖用 Fake/MockTransport 打桩。
- 新增行为必须有测试;修复缺陷先补回归测试。
- 覆盖率下限写在项目配置里(Python 在 `pyproject.toml` 的 `addopts`,
  TS 在根 `vitest.config.mts` 的 `thresholds`),不得为避免失败而下调。

## 5. 本地验证

```sh
npm run format:check             # Prettier + ruff format(含文档代码块)
npm run check                    # format + 全仓 lint + typecheck
npx nx test @beauty/web -- --run # TS 单项目(必须 -- --run)
npx nx test <python-project>     # Python 单项目
bash scripts/refactor-gate.sh <项目>  # 单项目完整门禁
node scripts/checks/docs.mjs       # 文档链接/漂移/新鲜度
bash scripts/check-python-size.sh     # Python 单文件 <=500 行 ratchet
```

## 6. Pull Request

PR 模板要求写明:改了什么、行为是否等价、验证命令、回滚方式。合并前至少满足:

- CI 全绿(format / lint / typecheck / test / coverage / alembic / e2e);
- 未混入无关改动,未弱化既有测试;
- 文档与代码同步(契约变更改 `docs/contracts/`,生成物用生成器刷新)。
