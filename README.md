# beauty-moon

基于 [Nx](https://nx.dev) 管理的 monorepo，包含 **React 前端应用**（`apps/web`）、**React 组件库**（`packages/design`）、**共享工具包**（`tools/eslint-config`）与 **Python 共享库 / 微服务**（`packages/*`、`services/*`）；Python 侧统一使用 [uv](https://docs.astral.sh/uv/) 管理依赖与虚拟环境（通过 [nxlv/python](https://github.com/lucasvieirasilva/nx-plugins) 插件集成到 Nx）。

## 环境要求

| 工具    | 版本                    | 说明                                                                            |
| ------- | ----------------------- | ------------------------------------------------------------------------------- |
| Node.js | >= 22.22.2（本机 24.x） | 运行 Nx 与 JS 工具链                                                            |
| npm     | 随 Node                 | 安装 JS 依赖                                                                    |
| Python  | 3.12.x                  | uv workspace 共享 venv，由根 `.python-version` 统一锁定                         |
| uv      | >= 0.5                  | Python 包管理 / 虚拟环境 / 构建                                                 |
| Docker  | 可选                    | 本地数据库默认用 compose 的 `postgres:16`（pgvector 镜像）；不用时可改回 SQLite |

## 本地开发（推荐）

本地默认用 Docker Compose 的 Postgres（每服务独立库）+ 文件系统产物 + 模型桩，不需要云 PG/Redis、Vercel 或真实 OAuth 凭据：

```sh
npm install
docker compose -f deploy/docker-compose.yml up -d postgres   # 本地数据库
npm run dev          # 先自动迁移到 alembic head,再起九个业务服务 + API 网关 + Vite SPA
npm run dev:status   # 健康检查
npm run dev:seed     # 演示账号/会话/产物/run
npm run dev:reset    # 重置本地 Postgres 库(8 个)与 SQLite/产物
```

离线/无 Docker 时,可把各服务 `.env` 里的 `<PREFIX>__DATABASE_URL` 换回 SQLite
(`sqlite+aiosqlite:///./<name>.db`),迁移脚本会走 SQLite 路径。

详见 [docs/local-dev.md](docs/local-dev.md)。API 网关(:8007) 现在是必需的,Web 的
`/api` 统一代理到 API 网关。

## 路线图与差距分析

活跃事项与未完成计划见 [docs/roadmap.md](docs/roadmap.md)（唯一真源）；架构与选型见 [docs/architecture.md](docs/architecture.md)。
历史缺口审计与旧方案文档已于 2026-12-02 清理，需要时见 git 历史。

## 工程规范

贡献流程与不可协商的编码规范见 [CONTRIBUTING.md](./CONTRIBUTING.md);安全报告见
[SECURITY.md](./SECURITY.md)。常用质量门禁:

```sh
npm run hooks:install   # 启用 commit-msg / pre-commit hooks
npm run format:check    # Prettier + ruff format(含 Markdown 代码块)
npm run check           # 格式 + 全仓 lint + typecheck
```

## 目录结构

```
beauty-moon/
├── apps/
│   ├── web/                    # Harness Agent 控制台（React + react-router + react-query + Tailwind + @beauty/design）
│   │   ├── src/                # 页面 / 组件 / 路由
│   │   ├── index.html
│   │   └── vite.config.ts      # react + tailwindcss 插件，@ -> src 别名
│   ├── site/                   # Next.js 官网（静态导出）
│   ├── blog/                   # Next.js 学习博客（MDX 内容、标签/系列/归档、RSS；SSR/ISR，数据取自 blog-service）
│   └── desktop/                # Electron 桌面应用：本地电脑模式（本机会话 / 文件 / 命令 / 本地 Agent）
├── packages/
│   ├── common/                 # Python 共享库：统一错误模型 / 配置 / 日志 / JWT 鉴权基座
│   ├── database/               # Python 共享库：Base/mixin、Repository、UoW、session
│   ├── events/                 # Python 共享库：事件信封、进程内总线、事务性 outbox
│   ├── evalkit/                # Python 共享库：统一评测平台（数据集/adapter/grader/基线/报告）
│   └── design/                 # React 组件库：BEM 类名 + 设计令牌，rspress 文档站
├── services/                   # Python 微服务（FastAPI）：account / orchestrator / gateway ...
├── labs/                       # 实验与学习区：源码入库、每 lab 依赖与锁文件独立（可显式单向引用主仓），不进主仓 workspace/Nx/CI 测试，生命周期见 labs/README.md
├── tools/
│   └── eslint-config/          # 共享 ESLint flat config(@beauty/eslint-config)
│       ├── configs/            # base.js / react.js 配置工厂
│       ├── index.js            # 导出 base / react
│       └── package.json         # eslint 插件依赖全部收敛于此
├── pyproject.toml              # uv workspace 容器（共享 venv）
├── .python-version             # 锁定 Python 3.12（整个 workspace）
├── uv.lock                     # uv 锁文件（所有 Python 项目共享，提交到 git）
├── nx.json                     # Nx 配置
├── tsconfig.base.json          # TS 基础配置（customConditions: @beauty/source）
└── package.json                # JS 依赖 + npm workspaces(packages/*、apps/*、tools/*)
```

## 常用命令

```sh
npx nx graph                     # 打开项目依赖关系图
npx nx run-many -t build         # 构建所有可构建项目
npx nx run-many -t test          # 运行所有测试
npx nx run-many -t lint          # 全仓库 lint(JS/TS 用 ESLint,Python 用 ruff)
npx nx show projects             # 列出所有项目
```

### 前端（web）

```sh
npx nx dev @beauty/web        # 启动 dev server（默认 5173 端口）
npx nx build @beauty/web      # tsc 类型检查 + vite 生产构建
npx nx preview @beauty/web    # 预览生产构建
npx nx typecheck @beauty/web  # 仅类型检查
npx nx lint @beauty/web        # ESLint(共享配置 tools/eslint-config)
npx nx test @beauty/web -- --run  # vitest + Testing Library 单测(不加 --run 是 watch 模式)
```

React 19 + TypeScript SPA：react-router v8 路由、@tanstack/react-query 数据层、Tailwind CSS v4 + `@beauty/design` 组件库（无本地 shadcn/ui 副本），详见 [apps/web/README.md](apps/web/README.md)。

### 桌面端（本地电脑模式）

```sh
npx nx run @beauty/desktop:dev       # Vite HMR + Electron
npx nx build @beauty/desktop         # renderer + main + preload 三端产物
npx nx typecheck @beauty/desktop     # 渲染进程 + 主进程两套 tsconfig
npx nx test @beauty/desktop -- --run # vitest（jsdom + node 两套）
npx nx lint @beauty/desktop
```

Electron 44 桌面应用:会话、文件读写与命令执行都在用户本机完成,与 `apps/web` 云端控制台并存。
主进程运行时在 `apps/desktop/src/main/local/`,模型走任意 OpenAI 兼容端点。详见 [apps/desktop/README.md](apps/desktop/README.md)。

### Python（common / database / events / services）

所有 Python 项目共享仓库根的 `.venv`（uv workspace，根 `pyproject.toml` 统一管理，Python 3.12）。下面以共享库 `common` 为例，其余项目同名替换：

```sh
npx nx run common:sync     # uv sync：更新仓库根共享 .venv
npx nx lint common         # ruff 检查
npx nx format common       # ruff 格式化
npx nx test common         # pytest（含覆盖率与 HTML 报告）
npx nx build common        # hatchling 构建 wheel/sdist 到 dist/
```

测试报告输出在根目录 `reports/` 与 `coverage/`（已被 git 忽略）。

## 新增项目

### TypeScript

```sh
npx nx g @nx/js:lib packages/<名称> --unitTestRunner=vitest --bundler=tsc
```

生成器沿用根 package.json 的 npm 作用域，新包命名为 `@beauty/<名称>`。

新项目接入共享 ESLint 配置(`tools/eslint-config`)只需三步:

1. 项目 `package.json` 的 `devDependencies` 加上 `"@beauty/eslint-config": "*"`(或 `npm install -D @beauty/eslint-config -w <项目名>`);
2. 项目根创建 `eslint.config.mjs`:React 项目用 `react()`,纯 TS 包用 `base()`;
3. 运行 `npx nx lint <项目名>` 验证(`nx.json` 已注册 `@nx/eslint` 插件,含该文件的项目自动获得 lint target)。

```js
// eslint.config.mjs —— React 项目
import { react } from '@beauty/eslint-config';

export default react();
```

```js
// eslint.config.mjs —— 纯 TS 包
import { base } from '@beauty/eslint-config';

export default base();
```

### Python（uv）

```sh
npx nx g @nxlv/python:uv-project <项目名> \
  --projectType=library \
  --directory=packages/<目录名> \
  --moduleName=<python模块名> \
  --pyenvPythonVersion=3.12 \
  --no-interactive
```

`--projectType=application` 可创建应用类项目（附带 `serve` 目标）。

## Python 依赖管理（uv）

```sh
npx nx run common:add requests      # 新增依赖（uv add）
npx nx run common:add --name pytest --group dev    # 新增 dev 依赖
npx nx run common:remove requests   # 移除依赖
npx nx run common:lock --update     # 更新 uv.lock
npx nx run common:sync              # 同步 .venv
```

依赖统一写在各项目的 `pyproject.toml`（dev 依赖合并到根 `[dependency-groups].dev`），锁定信息提交根 `uv.lock`（全 workspace 共享一份）。

## 其他

- **包作用域**：JS 包统一使用 `@beauty/*` 作用域（根包为 `@beauty/source`）；应用目录名不带 `beauty-` 前缀（`apps/web`），JS 包名即 `@beauty/<目录名>`。
- **源码解析**：`tsconfig.base.json` 通过 customConditions 让包间解析直接指向源码。
- **共享 venv**：所有 Python 项目共用仓库根 `.venv`（uv workspace），Python 统一 3.12，依赖只装一份。
- **发布**：Python 项目已内置 `@nxlv/python` 的 release 集成，TS 包可用 `npx nx release`。

## 许可证

[MIT](./LICENSE)
