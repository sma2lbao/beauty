# labs 实验与学习区

`labs/` 是主仓内的**实验与学习项目区**，两个用途同等重要：

- **实验/孵化**：验证一个想法，成熟后迁入主仓（`apps/`、`packages/`、`services/`）；
- **学习/留档**：学习过程中写的小项目，价值在于过程与结论，不要求转正，也不该做完就删。

无论哪种用途，都遵循同一组约束：**源码纳入版本管理、纳入主仓工具链与 CI、单向依赖（labs 可引用主仓，主仓不得反向引用 labs）、不部署不发布**。

## 索引

新增 lab 时在下方补一行（`scripts/checks/workspace.mjs` 会校验目录与索引一致）：

| slug | 主题 | 状态 | 文章 | 去向 |
| ---- | ---- | ---- | ---- | ---- |
| —    | —    | —    | —    | —    |

状态取值：`active`（进行中）、`paused`（暂停）、`archived`（已归档）；终态 `graduated`（已转正迁出）、`removed`（已清理删除）只在索引里留记录。

## 目录约定

每个项目占一个目录 `labs/<slug>/`（`slug` 用小写短横线命名），语言不限；同一个目录只放一个项目，需要同时写 TS 与 Python 时拆成两个 slug：

```text
labs/
  README.md
  <slug>/
    README.md          # 目标、状态、结论、运行方式（必填，见下方模板）
    package.json       # TypeScript 项目（可选）
    tsconfig.json
    src/
    pyproject.toml     # Python 项目（可选）
    lab_<slug>/
    tests/
    artifacts/         # 截图/演示产物，已 gitignore
```

- 目录名与包名：TS 用 `@beauty/lab-<slug>`，Python 分发名用 `lab-<slug>`、模块名用 `lab_<slug>`。
- 端口段 `4100–4199`；数据库名用 `lab_<slug>`；Docker Compose 项目名 `lab-<slug>`，避免与主仓服务冲突。
- 只忽略 `labs/*/artifacts/` 与各项目自己的 `.venv/`、`node_modules/`、`dist/` 等产物；**源码、配置、锁文件相关变更都入库**。
- labs 项目不部署、不写生产迁移；生命周期见下文「生命周期」。

### 每个项目的 README 模板

每个 `labs/<slug>/README.md` 顶部必须有一行 `状态：active`（或 `paused` / `archived`），正文至少写清四件事：**想验证什么、怎么跑、结论是什么、还剩下什么**。模板：

````md
# lab-<slug>：<一句话主题>

状态：active
开始：2026-11-18
文章：/blog/<slug>（可选）

## 想验证什么

## 运行方式

```sh
npx nx dev @beauty/lab-<slug>   # 或 npx nx run lab-<slug>:serve
```

端口 41xx；依赖的主仓包/外部服务。

## 结论

- 验证了什么 / 否定了什么，为什么。

## 遗留与下一步

- 值得转正的部分；没做完的坑；如果归档，写清「为什么停在这里」。
````

结论是学习型项目的主要产出：哪怕代码以后删了，结论也应该留在 README 与博客文章里。

## 新建 TypeScript 项目

1. 创建目录与文件：

   ```sh
   mkdir -p labs/<slug>/src
   ```

2. `labs/<slug>/package.json`：

   ```json
   {
     "name": "@beauty/lab-<slug>",
     "version": "0.1.0",
     "private": true,
     "type": "module",
     "scripts": {
       "dev": "vite",
       "build": "vite build",
       "test": "vitest run --passWithNoTests"
     },
     "dependencies": {
       "@beauty/design": "*"
     },
     "nx": {
       "tags": ["scope:labs"]
     }
   }
   ```

   - `name` 必须以 `@beauty/lab-` 开头且 `private: true`；
   - `nx.tags` 必须含 `scope:labs`；
   - 依赖主仓包直接写 `"@beauty/design": "*"`（或 `@beauty/app-utils` 等），由根 npm workspaces 自动链接；
   - 根 `devDependencies` 已提供 `vite`、`vitest`、`typescript`，labs 一般无需重复安装；需要额外依赖时在 labs 目录内 `npm install <pkg> -w @beauty/lab-<slug>`。

3. `labs/<slug>/tsconfig.json`（按 Vite/React 示例，非 React 可去掉 `jsx`）：

   ```json
   {
     "extends": "../../tsconfig.base.json",
     "compilerOptions": {
       "rootDir": "src",
       "outDir": "dist",
       "tsBuildInfoFile": "dist/tsconfig.tsbuildinfo",
       "emitDeclarationOnly": false,
       "module": "ESNext",
       "moduleResolution": "bundler",
       "lib": ["ES2022", "DOM", "DOM.Iterable"],
       "jsx": "react-jsx",
       "types": ["node"]
     },
     "include": ["src"],
     "references": [{ "path": "../../packages/design" }]
   }
   ```

   使用某个主仓包时在 `references` 里加上对应包路径（如 `../../packages/app-utils`），Nx 才能画出 labs → 主仓的依赖边。然后在根 `tsconfig.json` 的 `references` 增加 `{ "path": "./labs/<slug>" }`（或运行 `npx nx sync` 自动补齐），否则 `nx typecheck` 会提示 workspace out of sync。

4. 需要测试时，在 `labs/<slug>/` 下增加 `vitest.config.mts`（避免向上命中根 workspace 配置）：

   ```ts
   import { defineConfig } from 'vitest/config';

   export default defineConfig({
     test: {
       name: '@beauty/lab-<slug>',
       root: import.meta.dirname,
       watch: false,
       globals: true,
       environment: 'node',
       include: ['src/**/*.{test,spec}.{ts,tsx}'],
       reporters: ['default'],
       cacheDir: '../../node_modules/.vite/labs/<slug>',
     },
   });
   ```

5. 写 `labs/<slug>/README.md` 并在本文件「索引」登记，在仓库根执行 `npm install` 更新 `package-lock.json`，然后验证：

   ```sh
   npx nx show projects | grep 'lab-<slug>'
   npx nx lint @beauty/lab-<slug>
   npx nx typecheck @beauty/lab-<slug>
   npx nx test @beauty/lab-<slug> -- --run
   ```

## 新建 Python 项目

1. 用 Nx 生成器创建（在仓库根执行）：

   ```sh
   npx nx g @nxlv/python:uv-project lab-<slug> \
     --projectType=application \
     --directory=labs/<slug> \
     --moduleName=lab_<slug> \
     --pyenvPythonVersion=3.12 \
     --pyprojectPythonDependency=">=3.12,<4" \
     --tags=scope:labs \
     --no-interactive
   ```

2. 在根 `pyproject.toml` 的**三处显式清单**登记（缺一不可）：

   - `[project].dependencies` 增加 `"lab-<slug>"`；
   - `[tool.uv.workspace].members` 增加 `"labs/<slug>"`；
   - `[tool.uv.sources]` 增加 `lab-<slug> = { workspace = true }`。

3. 引用主仓 Python 包时，在 `labs/<slug>/pyproject.toml` 声明依赖与 workspace source，例如使用 `common`：

   ```toml
   [project]
   dependencies = ["common"]

   [tool.uv.sources]
   common = { workspace = true }
   ```

4. 写 `labs/<slug>/README.md` 并在本文件「索引」登记，然后同步并验证：

   ```sh
   npx nx run lab-<slug>:sync
   npx nx lint lab-<slug>
   npx nx test lab-<slug>
   ```

   同步会更新根 `uv.lock`，需要一并提交。

## 日常开发与门禁

- 跑单个 lab 用 Nx 项目名（TS 是 `@beauty/lab-<slug>`，Python 是 `lab-<slug>`），在仓库根执行；所有命令与主仓项目一致：`lint` / `typecheck` / `test` / `build`。
- 提交前至少过一遍 `npm run format:check`、`npx nx lint <project>`、`npx nx test <project> -- --run`（Python 为 `npx nx test <project>`）。
- CI 与本地等价：TS lab 进入 `affected-js` 的 lint/typecheck/build 与独立的 labs 测试步；Python lab 自动进入 `python-lint`、`python-test` 动态矩阵；`format-check` 覆盖全仓；`docs-check` 会跑 `node scripts/checks/workspace.mjs` 校验 labs 目录/README/状态/索引/边界。
- 锁文件（`package-lock.json`、`uv.lock`）与源码一起提交；新增依赖在仓库根执行 `npm install <pkg> -w @beauty/lab-<slug>`（TS）或改 `labs/<slug>/pyproject.toml` 后 `npx nx run lab-<slug>:sync`（Python）。

## 单向依赖边界

允许：

```ts
// labs/<slug>/src/main.ts —— 可以引用主仓包
import { Button } from '@beauty/design';
```

```python
# labs/<slug>/lab_<slug>/main.py —— 可以引用主仓包
import common
```

禁止：主仓 `apps/`、`packages/`、`services/`、`tools/`、`evals/` 中的任何源码或依赖清单引用 labs 的包、路径或模块（`@beauty/lab-*`、`labs/*`、`lab_*`）。该边界由以下门禁强制：

- 根 ESLint 配置（`@beauty/eslint-config` 的 `no-restricted-imports`）拦截 TS 反向 import；
- `node scripts/checks/workspace.mjs` 扫描 TS/Python 源码与依赖清单，并检查 Nx 项目图不存在主仓 → labs 的依赖边；
- CI 会把 labs 纳入 lint / format / typecheck / test 门禁（Python 项目自动进入 `python-lint`、`python-test` 矩阵；TS 项目进入 `affected-js` 与 `format-check`）。

## 生命周期

```text
立项/创建 → active（实验/学习迭代）→ 复盘（结论 + 文章）
                                      ├─ 转正 graduated：迁入主仓后删除 lab 目录
                                      └─ 归档 archived：保留源码与结论，不再跟进主仓升级
                                              └─ 清理 removed：确认无价值/长期损坏后删除
```

### 1. 立项与创建

- 在 `labs/README.md`「索引」占一行：slug、主题、状态 `active`；
- 按上面的 TS / Python 章节初始化项目，写 `labs/<slug>/README.md`（状态行 + 模板四段）；
- 登记 workspace、更新锁文件，本地跑通 lint / typecheck / test 后开 PR。

### 2. 实验 / 学习迭代

- 在 `labs/<slug>/` 内自由迭代，正常走 PR；可复用主仓包，但不能让主仓依赖它；
- 不部署、不写生产迁移、不进发布（`nx.json` 的 `release.projects` 已排除 `!@beauty/lab-*` 与 `!lab-*`）；
- 每轮验证后把结论补进 README，而不是只留在聊天记录里；阶段性停手时把状态改成 `paused` 并写清卡在哪。

### 3. 复盘与分享

- 结论先行：验证了什么、否定了什么、为什么，写进 README 的「结论」与「遗留」；
- 需要写文章时，frontmatter 的 `demo.path` 写 `labs/<slug>`，并填写 `run`、`port`、`status`（`runnable` / `archived`）；
- 截图/GIF 放 `labs/<slug>/artifacts/`（不提交），要发布时复制到 `apps/blog/public/blog/<slug>/`；
- 索引行补上文章链接，方便从 `labs/README.md` 反查笔记。

### 4. 转正（graduated）

适用于实验验证有效、值得长期维护的部分：

1. 迁入 `apps/`、`packages/` 或 `services/`，代码与测试一并搬走；
2. 把对主仓包的引用提升为目标项目自己的依赖，补齐目标项目的文档、配置与门禁；
3. 删除 `labs/<slug>/`，清理根登记：`tsconfig.json` references、`pyproject.toml` 三处清单、`package-lock.json` / `uv.lock`；
4. 索引行状态改 `graduated` 并写明去向；博客文章 `demo.path` 改为新路径（或注明已转正），截图迁到新项目文档；
5. 在目标项目的 PR/CHANGELOG 里注明来源 lab。

### 5. 归档（archived）

适用于学习完成、结论已记录、不打算继续维护，但源码与笔记值得保留的项目——**这是学习型 lab 的正常终点，不是失败**：

1. `labs/<slug>/README.md` 状态改 `archived`，补一段最终结论与「为什么停在这里」；
2. 源码保留在仓库中，可读、可 checkout 复现；索引行状态改 `archived`，文章 `demo.status` 改 `archived`；
3. 不再承诺跟进主仓升级：若后续主仓变更导致该 lab 门禁失败，二选一——修好（说明仍有价值）或进入清理。

### 6. 清理（removed）

适用于误建、重复、无学习价值，或归档后长期损坏无人修复的项目：

1. 删除 `labs/<slug>/`，同步移除根 `package.json` / `pyproject.toml` / 锁文件 / `tsconfig.json` 中的登记；
2. 索引行删除或标 `removed`，检查博客文章与文档里的引用（`demo.status` 改 `archived` 或指向新位置）；
3. 结论仍值得保留时，先把结论搬到文章或目标项目文档，再删代码。

## 产物与发布

- `labs/*/artifacts/` 继续被 `.gitignore` 忽略，截图/GIF 不要提交；需要展示时复制到 `apps/blog/public/` 等发布目录。
- `nx.json` 的 `release.projects` 已排除 `!@beauty/lab-*` 与 `!lab-*`，labs 不会进入发布流程。
- 删除 lab 时务必同步清理根 `package.json` / `pyproject.toml` / 锁文件 / `tsconfig.json` 中的登记，并跑一遍 `node scripts/checks/workspace.mjs` 确认没有悬空引用。

## 常见问题

- **主仓升级后老 lab 跑不起来？** 归档项目不承诺跟进升级；要么修，要么按「清理」删除，别让它长期拖红主仓 CI。
- **一个想法同时要 TS 和 Python？** 拆成两个 slug（如 `foo-web`、`foo-py`），各自独立登记。
- **能直接改主仓包来配合 lab 吗？** 可以提主仓 PR，但主仓代码不能反过来 import lab；需要临时改动用本地分支验证。
- **实验代码可以部署吗？** 不可以。labs 不部署、不写生产迁移、不进 release；要上线先转正。
- **artifacts 要提交吗？** 不提交，只提交源码、配置、README 与锁文件。
