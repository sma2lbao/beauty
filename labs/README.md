# labs 实验区

`labs/` 是主仓内的**实验/孵化项目区**：源码纳入版本管理，项目可以使用主仓的包，但主仓任何项目都不得反向依赖 `labs/`。

## 目录约定

每个实验项目占一个目录 `labs/<slug>/`（`slug` 用小写短横线命名），语言不限；同一个目录只放一个项目，需要同时写 TS 与 Python 时拆成两个 slug：

```text
labs/
  README.md
  <slug>/
    README.md          # 目标、运行方式、结论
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
- labs 项目不部署、不写生产迁移；成熟后迁入 `apps/`、`packages/` 或 `services/`，再删除 lab。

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

5. 在仓库根执行 `npm install` 更新 `package-lock.json`，然后验证：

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

4. 同步并验证：

   ```sh
   npx nx run lab-<slug>:sync
   npx nx lint lab-<slug>
   npx nx test lab-<slug>
   ```

   同步会更新根 `uv.lock`，需要一并提交。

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

## 产物与发布

- `labs/*/artifacts/` 继续被 `.gitignore` 忽略，截图/GIF 不要提交；需要展示时复制到 `apps/blog/public/` 等发布目录。
- `nx.json` 的 `release.projects` 已排除 `!@beauty/lab-*` 与 `!lab-*`，labs 不会进入发布流程。
- 实验结束：删除 `labs/<slug>/`，同步移除根 `package.json` / `pyproject.toml` / 锁文件中的登记，并更新相关文档。
