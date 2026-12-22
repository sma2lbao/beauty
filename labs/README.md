# labs 实验与学习区

`labs/` 是主仓内的**实验与学习项目区**，两个用途同等重要：

- **实验/孵化**：验证一个想法，成熟后迁入主仓（`apps/`、`packages/`、`services/`）；
- **学习/留档**：学习过程中写的小项目，价值在于过程与结论，不要求转正，也不该做完就删。

无论哪种用途，都遵循同一组约束：**源码纳入版本管理；每个 lab 自带依赖与锁文件，不登记主仓 npm/uv workspace、根 `tsconfig.json` 与 Nx 项目图；不跑主仓 CI 测试，只保留仓库卫生门禁；labs 可显式单向引用主仓包，主仓不得引用 labs；不部署不发布**。

## 索引

新增 lab 时在下方补一行（`scripts/checks/workspace.mjs` 会校验目录与索引一致）：

| slug       | 主题                                                        | 状态   | 文章 | 去向 |
| ---------- | ----------------------------------------------------------- | ------ | ---- | ---- |
| `sandboxd` | 给 Agent 用的 gVisor 沙箱服务（执行 API / 出网代理 / 审计） | active | —    | —    |

状态取值：`active`（进行中）、`paused`（暂停）、`archived`（已归档）；终态 `graduated`（已转正迁出）、`removed`（已清理删除）只在索引里留记录。

## 目录约定

每个项目占一个目录 `labs/<slug>/`（`slug` 用小写短横线命名），语言不限；同一个目录只放一个项目，需要同时写 TS 与 Python 时拆成两个 slug：

```text
labs/
  README.md
  <slug>/
    README.md          # 目标、状态、结论、运行方式（必填，见下方模板）
    package.json       # TypeScript 项目（可选）
    package-lock.json  # TS 独立锁文件（必填，提交）
    node_modules/      # 本地依赖（忽略）
    tsconfig.json      # 独立 TS 配置（不 extends 根配置）
    src/
    pyproject.toml     # Python 项目（可选）
    uv.lock            # Python 独立锁文件（必填，提交）
    .venv/             # 本地虚拟环境（忽略）
    lab_<slug>/
    tests/
    artifacts/         # 截图/演示产物，已 gitignore
```

- 目录名与包名：TS 用 `@beauty/lab-<slug>`，Python 分发名用 `lab-<slug>`、模块名用 `lab_<slug>`。
- 每个 lab 自带锁文件：TS 是 `labs/<slug>/package-lock.json`，Python 是 `labs/<slug>/uv.lock`，与源码一起提交；`node_modules/`、`.venv/`、`dist/` 等产物由根 `.gitignore` 忽略。
- 根 `package.json` 的 `workspaces` 只包含 `packages/*`、`apps/*`、`tools/*`；根 `pyproject.toml` 的 uv workspace 只登记主仓项目；根 `tsconfig.json` 不引用 labs；`.nxignore` 忽略 `labs/**`。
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
cd labs/<slug>
npm install && npm run dev   # 或 uv sync && uv run ...
```

端口 41xx；显式依赖的主仓包/外部服务。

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

2. `labs/<slug>/package.json`（自带工具链，不依赖根 `devDependencies`）：

   ```json
   {
     "name": "@beauty/lab-<slug>",
     "version": "0.1.0",
     "private": true,
     "type": "module",
     "scripts": {
       "dev": "vite",
       "build": "vite build",
       "typecheck": "tsc --noEmit",
       "test": "vitest run --passWithNoTests"
     },
     "dependencies": {},
     "devDependencies": {
       "typescript": "~6.0.3",
       "vite": "^8.3.8",
       "vitest": "~4.1.0"
     }
   }
   ```

   - `name` 必须以 `@beauty/lab-` 开头且 `private: true`；
   - 不声明 `nx.tags`，labs 不是 Nx 项目；
   - 需要额外依赖时在 `labs/<slug>/` 内执行 `npm install <pkg>`，由该目录的 `package-lock.json` 锁定；
   - 引用主仓包必须显式写进 `dependencies`（单向依赖），由 lab 自己的锁文件解析传递依赖，例如：

     ```json
     {
       "dependencies": {
         "@beauty/design": "file:../../packages/design"
       }
     }
     ```

     归档时建议先用 `npm pack` 把主仓包打成 tarball，再用 `file:` 指向 tarball，冻结成不可变快照。

3. `labs/<slug>/tsconfig.json`（独立配置，不 `extends` 根 `tsconfig.base.json`）：

   ```json
   {
     "compilerOptions": {
       "target": "ES2022",
       "module": "ESNext",
       "moduleResolution": "bundler",
       "strict": true,
       "noEmit": true,
       "skipLibCheck": true,
       "isolatedModules": true,
       "lib": ["ES2022", "DOM", "DOM.Iterable"],
       "jsx": "react-jsx",
       "types": ["node"],
       "customConditions": ["@beauty/source"]
     },
     "include": ["src"]
   }
   ```

   引用主仓 `@beauty/*` 源码包时保留 `customConditions: ["@beauty/source"]`；纯独立项目可以去掉。

4. 需要测试时，在 `labs/<slug>/` 下增加 `vitest.config.mts`：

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
       cacheDir: 'node_modules/.vite',
     },
   });
   ```

5. 写 `labs/<slug>/README.md` 并在本文件「索引」登记，然后在 lab 目录安装并验证（锁文件一并提交）：

   ```sh
   cd labs/<slug>
   npm install
   npm run typecheck
   npm test
   ```

   不要在仓库根执行 `npm install -w @beauty/lab-<slug>`，也不要修改根 `package.json` / `package-lock.json`。

## 新建 Python 项目

1. 创建目录与 `labs/<slug>/pyproject.toml`：

   ```sh
   mkdir -p labs/<slug>/lab_<slug> labs/<slug>/tests
   ```

   ```toml
   [project]
   name = "lab-<slug>"
   version = "0.1.0"
   requires-python = ">=3.12,<4"
   dependencies = []

   [dependency-groups]
   dev = ["pytest>=9.2.0", "ruff>=0.17.4"]

   [tool.pytest.ini_options]
   asyncio_mode = "auto"
   ```

   - 不需要在根 `pyproject.toml` 登记；
   - 引用主仓 Python 包时写显式路径依赖（单向依赖），解析结果进入 lab 自己的 `uv.lock`：

     ```toml
     [project]
     dependencies = ["common"]

     [tool.uv.sources]
     common = { path = "../../packages/common" }
     ```

     归档时可先用 `uv build` 把主仓包打成 wheel，再用 `path` 指向 wheel，冻结成不可变快照。

2. 在 lab 目录同步，生成独立的 `labs/<slug>/uv.lock` 与 `labs/<slug>/.venv`：

   ```sh
   cd labs/<slug>
   uv sync
   ```

   根 `uv sync` 不会安装 lab 依赖；锁文件 `uv.lock` 与源码一起提交。

3. 写 `labs/<slug>/README.md` 并在本文件「索引」登记，然后验证：

   ```sh
   cd labs/<slug>
   uv run ruff check .
   uv run pytest
   ```

## 日常开发与门禁

- 每个 lab 在自己的目录执行安装、运行与测试；仓库根的 `npm install` / `npm ci`、`uv sync`、`nx run-many`、`nx affected` 都不会安装或运行 labs。
- 主仓 CI **不跑 lab 测试**，只保留仓库卫生门禁：`docs-check` 里的 `node scripts/checks/workspace.mjs`。它校验 labs 目录/README/状态/索引、源码未被忽略、artifacts 仍忽略、每个 lab 自带锁文件且锁文件入库、根 `workspaces` / `tsconfig.json` / `pyproject.toml` / 锁文件不登记 labs、主仓源码与依赖清单不引用 labs、Nx 项目图不含 labs 项目、release 排除 labs。
- 根 `format-check` 的 Prettier / ruff format 仍覆盖 labs 的文本格式；这是纯工具检查，不安装 lab 依赖。
- 本地提交前在对应 lab 目录跑完 typecheck / lint / test；主仓门禁不替你跑 lab 测试。

## 单向依赖边界

允许（显式单向依赖）：

```json
// labs/<slug>/package.json —— 可以显式引用主仓包
{
  "dependencies": {
    "@beauty/design": "file:../../packages/design"
  }
}
```

```ts
// labs/<slug>/src/main.ts —— 可以引用主仓包
import { Button } from '@beauty/design';
```

```toml
# labs/<slug>/pyproject.toml —— 可以显式引用主仓包
[project]
dependencies = ["common"]

[tool.uv.sources]
common = { path = "../../packages/common" }
```

```python
# labs/<slug>/lab_<slug>/main.py —— 可以引用主仓包
import common
```

引用主仓包是 lab 的显式依赖，解析结果写入 lab 自己的锁文件；主仓不感知 lab。`file:` / `path` 跟随主仓源码，主仓升级可能让活跃 lab 失配，归档 lab 建议改用 tarball / wheel 快照。

禁止：主仓 `apps/`、`packages/`、`services/`、`tools/`、`evals/` 中的任何源码或依赖清单引用 labs 的包、路径或模块（`@beauty/lab-*`、`labs/*`、`lab_*`）；根 `package.json` 的 `workspaces`、根 `pyproject.toml`、根 `tsconfig.json` 与根锁文件不得登记 labs。该边界由以下门禁强制：

- 根 ESLint 配置（`@beauty/eslint-config` 的 `no-restricted-imports`）拦截 TS 反向 import；
- `node scripts/checks/workspace.mjs` 扫描主仓 TS/Python 源码与依赖清单，检查根 workspace / tsconfig / pyproject / 锁文件不含 labs，检查 Nx 项目图不含 labs 项目，并要求每个 lab 自带锁文件；
- `nx.json` 的 `release.projects` 排除 `!@beauty/lab-*` 与 `!lab-*`。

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
- 在 lab 目录安装并生成独立锁文件，本地跑通 typecheck / lint / test 后开 PR；
- 根 workspace / `tsconfig.json` / `pyproject.toml` / 锁文件不做任何登记。

### 2. 实验 / 学习迭代

- 在 `labs/<slug>/` 内自由迭代，正常走 PR；可显式引用主仓包，主仓不得依赖它；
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
2. 把 lab 对主仓包的显式依赖提升为目标项目自己的依赖，补齐目标项目的文档、配置与门禁；
3. 删除 `labs/<slug>/`（含 lab 自己的 `package-lock.json` / `uv.lock`）；根登记本来就没有，无需清理；
4. 索引行状态改 `graduated` 并写明去向；博客文章 `demo.path` 改为新路径（或注明已转正），截图迁到新项目文档；
5. 在目标项目的 PR/CHANGELOG 里注明来源 lab。

### 5. 归档（archived）

适用于学习完成、结论已记录、不打算继续维护，但源码与笔记值得保留的项目——**这是学习型 lab 的正常终点，不是失败**：

1. `labs/<slug>/README.md` 状态改 `archived`，补一段最终结论与「为什么停在这里」；
2. 源码与 lab 锁文件保留在仓库中，可读、可 checkout 复现；索引行状态改 `archived`，文章 `demo.status` 改 `archived`；
3. 建议把对主仓包的 `file:` / `path` 依赖换成 tarball / wheel 快照，避免主仓升级后失配；
4. 主仓 CI 不跑 lab 测试，归档项目不会拖红主仓；后续本地跑不起来时，修好或进入清理。

### 6. 清理（removed）

适用于误建、重复、无学习价值，或归档后长期损坏无人修复的项目：

1. 删除 `labs/<slug>/`（含 lab 自己的锁文件与环境目录）；根 `package.json` / `pyproject.toml` / `tsconfig.json` / 根锁文件本来就没有登记，无需同步移除；
2. 索引行删除或标 `removed`，检查博客文章与文档里的引用（`demo.status` 改 `archived` 或指向新位置）；
3. 结论仍值得保留时，先把结论搬到文章或目标项目文档，再删代码。

## 产物与发布

- `labs/*/artifacts/` 继续被 `.gitignore` 忽略，截图/GIF 不要提交；需要展示时复制到 `apps/blog/public/` 等发布目录。
- `nx.json` 的 `release.projects` 已排除 `!@beauty/lab-*` 与 `!lab-*`，labs 不会进入发布流程。
- 删除 lab 时只需删除 `labs/<slug>/` 并跑一遍 `node scripts/checks/workspace.mjs` 确认没有悬空引用。

## 常见问题

- **主仓升级后老 lab 跑不起来？** 主仓 CI 不跑 lab 测试，不会拖红主仓；在 lab 目录用自带锁文件重装并修复，归档项目可以转成 tarball / wheel 快照或按「清理」删除。
- **一个想法同时要 TS 和 Python？** 拆成两个 slug（如 `foo-web`、`foo-py`），各自独立登记。
- **能直接改主仓包来配合 lab 吗？** 可以提主仓 PR，但主仓不感知 lab；lab 通过显式依赖消费主仓包，升级后自行更新自己的锁文件或快照。
- **为什么不用 `npx nx` 跑 lab？** labs 退出主仓 Nx 项目图，避免主仓工具链反向感知 labs；直接用 lab 自己的脚本（`npm run ...` / `uv run ...`）。
- **实验代码可以部署吗？** 不可以。labs 不部署、不写生产迁移、不进 release；要上线先转正。
- **artifacts 要提交吗？** 不提交，只提交源码、配置、README 与锁文件。
