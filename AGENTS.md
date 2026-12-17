# AGENTS.md

**beauty-moon** 是基于 [Nx](https://nx.dev) 的 polyglot monorepo:JS/TS 走 npm workspaces(`packages/*`、`apps/*`、`tools/*`),Python 走 [uv](https://docs.astral.sh/uv/) workspace(经 [@nxlv/python](https://github.com/lucasvieirasilva/nx-plugins) 插件编排)。所有命令默认在仓库根目录执行。

## 项目结构

| 路径                          | Nx 项目名               | 类型              | 技术栈                                                                                                                                                                                                                                             |
| ----------------------------- | ----------------------- | ----------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `apps/web`                    | `@beauty/web`           | React 应用        | React 19 + react-router v8 + @tanstack/react-query + Tailwind CSS v4 + `@beauty/design` 组件库,Vite 8                                                                                                                                              |
| `apps/site`                   | `@beauty/site`          | Next.js 官网      | Next.js App Router + Tailwind CSS v4 + `@beauty/design` 令牌;静态导出(`output: 'export'`),部署 Vercel                                                                                                                                              |
| `apps/blog`                   | `@beauty/blog`          | Next.js 学习博客  | Next.js App Router + MDX 渲染 + Tailwind CSS v4 + `@beauty/design` 令牌;**SSR/ISR**(不再静态导出),页面数据经 api-gateway `/api/blog/*` 取自 blog-service;RSS 由服务端生成;含 `/topics` 专题落地页与章节侧栏;部署 Vercel                            |
| `apps/desktop`                | `@beauty/desktop`       | Electron 桌面应用 | Electron 44 + React 19 + Tailwind CSS v4 + `@beauty/design`;**本地电脑模式**:会话/文件/命令都在本机执行,主进程运行时在 `src/main/local/`,与 `apps/web` 云端模式并存可切换;详见其 README                                                            |
| `packages/design`             | `@beauty/design`        | React 组件库      | 纯 CSS + `bd-` 前缀 BEM 类名 + `--bd-*` 设计令牌;rspress 文档站                                                                                                                                                                                    |
| `packages/common`             | `common`                | Python 库         | 服务基础设施:统一错误模型、配置基类、结构化日志、JWT 鉴权基座(JWKS)、交付物存储抽象;hatchling + pytest + ruff                                                                                                                                      |
| `packages/database`           | `database`              | Python 库         | 数据库基座:命名约定、Base/mixin、session_scope、Repository(账号隔离+统一 404)、AccountMixin(账号私有表)、UnitOfWork、Postgres 集成夹具;hatchling + pytest + ruff                                                                                   |
| `packages/events`             | `events`                | Python 库         | 事件信封(含账号)、进程内总线、事务性 outbox(仓储/dispatcher)、消费幂等;hatchling + pytest + ruff                                                                                                                                                   |
| `packages/evalkit`            | `evalkit`               | Python 库         | 统一评测平台:数据集 schema、adapter/grader 分层、基线漂移门禁、JSON/JUnit/Markdown/HTML 报告;仅标准库 + pytest/ruff                                                                                                                                |
| `services/agent-orchestrator` | `agent-orchestrator`    | Python 服务       | FastAPI + uvicorn(:8002):run 编排/事件溯源/LangGraph 执行图(阶段 A);对话内写操作确认(pending 落库 + confirm/cancel 端点);MCP 预设(Notion 一键授权,入口并入 `/connectors`,侧栏不再单列、`/mcp` 仅兼容直链)与工具 annotations 风险分级(读/写/DANGER) |
| `services/llm-gateway`        | `llm-gateway`           | Python 服务       | FastAPI + litellm(:8003):全平台唯一模型出口,统一路由与 502 错误契约                                                                                                                                                                                |
| `services/connector-service`  | `connector-service`     | Python 服务       | FastAPI + uvicorn(:8004):连接器平台(OAuth 授权会话/凭证托管/连接生命周期:刷新单飞+24h 巡检+outbox 生命周期事件;支持 OAuth 与静态令牌两种连接方式;**内置 GitHub provider**(GitHub App user-to-server,8 读 + 3 写);执行面供 tool-service 代理)       |
| `services/knowledge-service`  | `knowledge-service`     | Python 服务       | FastAPI + uvicorn(:8006):文档知识库(分块/嵌入/检索;嵌入提供方可插拔)                                                                                                                                                                               |
| `services/account-service`    | `account-service`       | Python 服务       | FastAPI + uvicorn(:8001):账号/配额/usage/API Key + 会话/设备(自建认证:注册/邮箱密码登录/旋转式刷新令牌/内部签发 + OIDC 发现/JWKS,签名密钥可经 `SIGNING_KEY_PATH` 持久化,见其 README)                                                               |
| `services/workspace-service`  | `workspace-service`     | Python 服务       | FastAPI + uvicorn(:8005):工作区/交付物元数据/对象存储(沙箱生命周期阶段 B)                                                                                                                                                                          |
| `services/tool-service`       | `tool-service`          | Python 服务       | FastAPI + uvicorn(:8008):内置工具服务(catalog/执行/审计/ask_question;沙箱经 workspace-service 创建);设计见 `docs/contracts/tool-service.md`                                                                                                        |
| `services/eval-service`       | `eval-service`          | Python 服务       | FastAPI + uvicorn(:8009):评测运行索引/摘要/用例分页/单用例/基线批准;报告超 64KB 转对象存储并可配保留期常驻清理,下载报告写审计,可下发 COS 生命周期规则,CI 用内部密钥上报,读取在鉴权开启时校验账号 JWT、关闭时匿名只读                               |
| `services/blog-service`       | `blog-service`          | Python 服务       | FastAPI + uvicorn(:8010):博客文章/标签/系列/专题/归档存储与聚合,公共只读 API + 内部管理写 API,`import-topic` 批量导入专题目录,事务性 outbox 在发布后回调 Next 失效 ISR;库 `beauty_blog`                                                            |
| `services/mcp-service`        | `mcp-service`           | Python 服务       | FastAPI + uvicorn(:8011):通用 MCP 接入层,官方 MCP SDK、Streamable HTTP、OAuth 资源服务、provider 注册、工具运行时;blog 是第一个 provider,网关透明转发 `/api/mcp/*`                                                                                 |
| `services/api-gateway`        | `api-gateway`           | Python 服务       | FastAPI + uvicorn(:8007):同源 `/api` 门面;Cookie 会话、代理、限流、下载、stream token;`/api/blog/*` 博客匿名只读代理与 `/api/mcp/*` MCP 透明代理(协议/鉴权在 mcp-service)                                                                          |
| `tools/eslint-config`         | `@beauty/eslint-config` | 共享工具包        | ESLint 10 flat config(`base`/`react` 工厂);eslint 插件依赖收敛于此                                                                                                                                                                                 |

微服务架构设计(定稿)见 `docs/architecture.md`:微服务放 `services/`(部署单元),共享库实名命名(不用 `py-` 前缀),新 Python 项目必须在根 `pyproject.toml` 登记 uv workspace members。

`labs/<slug>/` 是入库的实验与学习区(源码入库;每个 lab 自带依赖与锁文件,不登记根 npm/uv workspace、根 tsconfig 与 Nx 项目图;不跑主仓 CI 测试,只保留仓库卫生门禁;`labs/*/artifacts/` 仍忽略),遵循单向依赖:labs 可显式引用主仓包,主仓不得引用 labs;每个 lab 需有带状态行的 README 并在 `labs/README.md` 索引登记,新建 TS/Python 项目与完整生命周期见 `labs/README.md`。

环境要求:Node.js >= 22.22.2(jsdom 30 与 undici 8 的下限);Python 3.12(根 `.python-version` 锁定);uv >= 0.5;Docker(可选,本地数据库默认用 compose 的 postgres:16,不用时可把 `<PREFIX>__DATABASE_URL` 改回 SQLite,见 `docs/local-dev.md` §7.1)。

## 常用命令

### 全仓库

```sh
npx nx show projects        # 列出所有项目
npx nx run-many -t lint     # 全仓库 lint(JS/TS 用 ESLint,Python 用 ruff)
npx nx run-many -t build    # 构建所有可构建项目
npx nx graph                # 打开项目依赖关系图

npm run dev                 # 本地一键启动(十个业务服务 + API 网关 + web;详见 docs/local-dev.md)
npm run dev:status          # 本地健康检查
npm run dev:migrate         # 本地数据库(默认 compose Postgres)迁移到 alembic head(dev 启动前自动执行)
npm run dev:seed            # 写入演示数据
npm run dev:reset           # 重置本地 Postgres 库(8 个)与 SQLite/产物
```

### TypeScript / React

`nx.json` 配置了 `testMode: "watch"`,因此 **`npx nx test <项目>` 是 vitest watch 模式,会挂住不退出**。脚本/agent 场景务必追加 `-- --run`:

```sh
npx nx test @beauty/web -- --run       # 一次性运行测试(推荐)
npx nx test @beauty/design -- --run

npx nx dev @beauty/web                 # Vite dev server(5173 端口,交互开发用)
npx nx build @beauty/web               # tsc --noEmit + vite 生产构建
npx nx run @beauty/site:dev            # Next.js 官网 dev(3000 端口)
npx nx build @beauty/site              # Next.js 静态导出(产物 apps/site/out)
npx nx run @beauty/blog:dev            # 学习博客 dev(3001 端口)
npx nx build @beauty/blog              # next build(SSR 产物;feed.xml 由 /feed.xml 路由转发)
npx nx typecheck @beauty/web           # 仅类型检查(web/design 同名)
npx nx lint @beauty/web                # ESLint(共享配置 tools/eslint-config)
npx nx lint @beauty/web -- --fix       # ESLint 自动修复
npx nx build @beauty/design            # tsc emit ESM 到 dist
npx nx run @beauty/design:docs:dev     # rspress 文档站
```

注意:`test-ci` target 是 atomized task,本地运行要求 Nx Cloud,请勿使用。

### 质量与发布门禁(重构后新增,W0–W4)

```sh
bash scripts/refactor-gate.sh @beauty/web   # 单项目全门禁:lint/typecheck/test/build(+覆盖率)/docs
bash scripts/refactor-gate.sh --affected    # 只跑受影响项目(不收集覆盖率)
node scripts/checks/docs.mjs                  # docs prettier + 相对链接/锚点 + 文档漂移(端口/覆盖率/CI/业务域/版本/已删除路径)
node scripts/checks/docs-drift.cjs            # 单独跑文档漂移门禁（被 docs.mjs 调用）
node scripts/checks/workspace.mjs           # 归档/索引/生成物/labs 独立依赖与边界检查
node scripts/checks/versions.mjs            # 23 处版本字段 + Python 下限 + CHANGELOG + release 配置一致性
bash scripts/golden-run/golden-run.sh       # 黄金 run 冒烟(进程内 ASGI,零网络,9 阶段)
node scripts/checks/audit-allowlist.mjs --check      # 安全豁免到期校验(allowlist 必须带 owner+expires)
npm run docs:check                          # = node scripts/checks/docs.mjs
npm run format:check                        # 全仓格式门禁(Prettier + ruff format,含 docs 代码块)
npm run check                               # format:check + 全仓 lint + typecheck
npm run hooks:install                       # 启用 .githooks(commit-msg + pre-commit)
docker compose -f deploy/docker-compose.yml config -q   # 部署编排静态校验
npx nx release --dry-run                    # 发布流程预演(不落改动;实际发版由维护者执行)
```

覆盖率阈值:Python 15 个项目在各自 `pyproject.toml` 的 addopts 里带 `--cov-fail-under`(common 84 / database 88 / events 96 / evalkit 85 / agent-orchestrator 82 / llm-gateway 95 / connector 91 / knowledge 90 / account 77 / workspace 81 / tool-service 82 / api-gateway 81 / eval-service 80 / blog-service 85 / mcp-service 80);TS 5 个包的 v8 thresholds 单源在根 `vitest.config.mts` 的 `export const thresholds`。改门禁数字时两处一起改。

CI(`.github/workflows/ci.yml`)共 16 job:setup(轻量:只解析 Python 项目矩阵)/ docs-check / security-audit / affected-js / affected-js-web / python-lint(单 job run-many 全部 Python 项目)/ python-test×15 / lock-check / alembic-check(单 job 并行 8 服务,真 Postgres)/ docker-build(compose 静态校验)/ docker-image-python / docker-image-web(双镜像并行构建)/ e2e(golden-run R-33 端到端冒烟 + eval 行为回归 + 平台评测 + 评测上报)/ format-check(Prettier + ruff format)/ commit-lint(Conventional Commits)/ ci-gate(聚合全部 job,main 分支规则集唯一的必需检查)。改完 workflow 必须 `js-yaml` 解析 + 校验 `${{` 与 `}}` 成对。

### Python(common / database / events / evalkit / agent-orchestrator / llm-gateway / connector-service / knowledge-service / account-service / workspace-service / tool-service / eval-service / blog-service / mcp-service / api-gateway)

```sh
npx nx run common:sync  # uv sync:同步仓库根共享 .venv(依赖变更后必跑)
npx nx lint common      # ruff check
npx nx format common     # ruff format
npx nx test common       # uv run pytest(含覆盖率,报告写入根 reports/ 与 coverage/)
npx nx build common      # hatchling 构建 wheel/sdist
npx nx run agent-orchestrator:serve  # uvicorn :8002(run 编排 API)
npx nx run llm-gateway:serve         # uvicorn :8003(模型网关)
npx nx run connector-service:serve   # uvicorn :8004(连接器服务)
npx nx run knowledge-service:serve   # uvicorn :8006(知识库)
npx nx run account-service:serve     # uvicorn :8001(账号/会话)
npx nx run workspace-service:serve   # uvicorn :8005(工作区/交付物)
npx nx run tool-service:serve        # uvicorn :8008(内置工具服务:工具目录/执行/审计)
npx nx run eval-service:serve        # uvicorn :8009(评测服务:运行索引/摘要/用例分页/基线批准)
npx nx run eval-service:maintenance  # 保留期 purge/loop 与 COS 生命周期 lifecycle
npx nx run blog-service:serve        # uvicorn :8010(博客内容服务)
npx nx run mcp-service:serve         # uvicorn :8011(通用 MCP 接入层)
npx nx run api-gateway:serve         # uvicorn :8007(FastAPI 网关,同源 /api)
npx nx run evalkit:eval              # 统一评测平台:跑全部套件并与基线比对
npx nx run evalkit:eval-baseline     # 人工更新 evals/baselines/*.json
```

`common`/`database`/`events`/`evalkit` 是共享库,含 lint/format/test/build/sync/add/remove;`agent-orchestrator`/`llm-gateway`/`connector-service`/`knowledge-service`/`account-service`/`workspace-service`/`tool-service`/`eval-service`/`blog-service`/`api-gateway` 是应用(无 build target):`agent-orchestrator` 测试走 aiosqlite 文件库,不依赖外部 DB(含对话内写操作确认链路);`llm-gateway` 测试对 litellm 全打桩,不发真实请求;`connector-service` 测试全 MockTransport、零网络(授权/刷新/执行/巡检/outbox/账号应用凭证);`knowledge-service` 默认用本地词法嵌入提供方,网关提供方用 httpx.MockTransport 打桩,零网络;`account-service`/`workspace-service` 测试走 aiosqlite 文件库 + 临时对象目录;`tool-service` 测试对 workspace-service 沙箱与知识服务全打桩(FakeSandboxClient/FakeToolClient),零网络;`eval-service` 测试走 aiosqlite 文件库 + 直接调用服务层(pytest-asyncio),零网络;`blog-service` 测试走 aiosqlite 文件库 + httpx MockTransport(outbox 回调),零网络;MCP 预设与工具 annotations 风险分级由 `agent-orchestrator` 测试覆盖(HTTP 全打桩)。

**注意**:`npx nx sync <项目>` 会被 Nx 内置的 sync-generators 命令抢占而不执行 uv sync,必须用 `npx nx run <项目>:sync` 显式形式。

**Vercel 部署注意**:当前部署主线是 hybrid(见 `docs/operations/hybrid-deployment.md`):Vercel 承载 `apps/web` / `apps/site` 静态层、`apps/blog` 的 SSR/ISR 与 `/api` rewrite,10 个 Python 服务在腾讯云轻量(首尔)上用 Docker Compose 部署;PostgreSQL 15 / Redis / sandboxd(gVisor+Docker)在同 VPC 的另一台基础设施机上,通过内网访问(当前生产暂经公网 IP 连接,PG/Redis 尚未启用 TLS,建议尽快切内网或加固)。仓库根有 `nx.json`,Vercel 会把仓库识别为 Nx monorepo 并改写 install/build 命令,新建 Vercel 项目时需显式覆盖(JS 项目由各自的 `vercel.json` 处理)。`apps/web/vercel.json`(`/api/:path*` → `https://api.beautymoon.cn/api/:path*`)与 `packages/design/vercel.json`(文档站)保留;`services/*` 已不再有 `vercel.json` / `.python-version` / `[tool.vercel]`,`scripts/check-vercel-config.py` 已于 2026-11-12 删除,`scripts/checks/workspace.mjs` 覆盖归档/索引/生成物与 labs 独立依赖/边界检查。

### 依赖管理

**Python 一律走 nx target(底层是 uv),不要直接 `pip install`:**

```sh
npx nx run common:add requests                     # 新增依赖(写项目 pyproject.toml,更新根 uv.lock)
npx nx run common:add --name pytest --group dev     # dev 依赖(写入该项目 [dependency-groups].dev)
npx nx run common:remove requests
npx nx run common:lock --update                     # 更新 uv.lock
npx nx run common:sync                              # 变更后同步 .venv
```

**JS** 修改对应项目 `package.json` 后在仓库根执行 `npm install`(npm workspaces,根 `package-lock.json` 锁定)。受限环境(如 agent 沙箱)下 `~/.npm` 不可写会直接失败,用仓库本地缓存:`npm_config_cache="$PWD/.npm-cache" npm install ...`(该目录已被 gitignore)。

## 代码风格

- **TypeScript**:`strict: true`、ESM、`nodenext` 模块解析、target es2022(根 `tsconfig.base.json`);Prettier 单引号(根 `.prettierrc`);ESLint 10 flat config 统一于 `tools/eslint-config`,格式交给 Prettier、ESLint 只管质量。
- **包命名**:JS 包统一 `@beauty/<目录名>` 作用域(根包 `@beauty/source`);应用目录名不带 `beauty-` 前缀;Python 共享库实名命名(`common`/`database`/`events`/`evalkit`…),不用 `py-` 前缀,并避开 stdlib 与主流库的顶层名(如 `agents`、`platform`)。
- **`apps/web`**:路径别名 `@` → `src/`(`vite.config.ts`);基础组件统一从 `@beauty/design` 引用(本地不再维护 shadcn/ui 副本),主题令牌经 `@beauty/design/tailwind.css` 引入。Vite dev 把 `/api`→FastAPI 网关(`:8007`,API 网关再转发 runtime/account/workspace/knowledge),`/knowledge-api`→knowledge-service(`:8006`)、`/account-api`→account-service(`:8001`)、`/workspace-api`→workspace-service(`:8005`) 保留给 token 模式联调,所以本地先起 API 网关与对应服务;界面是 ardot 设计稿《Harness Agent Web 控制台》落地的**暗色控制台**(`src/index.css` 的 `--ha-*` 令牌 + 靛蓝主色);**结构分工**(W6 收敛,见 docs/refactoring/verification/007-w6.md):`src/components/console/` 只留外壳(console-layout/sidebar/topbar/status-bar)与通用原语(ui/dialog/button-class/markdown/diff-view),业务域组件一律在 `src/features/<domain>/`(20 个域,数据层是 `features/<domain>/use-<domain>-model.ts`),`pages/` 只做组装、不写取数;体量与分层由 `apps/web/eslint.config.mjs` 兜底:源文件 ≤400 行(测试 ≤700,error)、`features/**` 不得 import `@/pages`、console 原语不得 import `@/features`;页面:`/` 是**工作台/会话工作台**(`src/pages/chat.tsx` + `src/lib/conversations-api.ts`:发消息走 SSE 流式(`/messages/stream` 的 meta/delta/done)——**先由服务端分流**:简单对话直接由模型答一条(**正文边产出边渲染**,不建 run、不需审批),复杂任务才建 run 并规划(进行中则并入追加指令);发送方式可选 自动/对话/任务;Agent 回复由服务端落成 assistant 消息,实时过程由事件流翻译;多轮上下文由服务端注入;审批/确认就地给按钮)、`/runs`(任务编排看板 + 运行详情抽屉,`src/lib/runs-api.ts`)、`/changes`(变更与产物/Diff 查看器,`src/lib/workspace-api.ts`)、`/knowledge`(知识库入库/清单/检索预览,`src/lib/knowledge-api.ts`)、`/settings`(账号/会话,`src/lib/account-api.ts`)、`/workspace`(工作区中心:工作区清单/新建/重命名/删除工作区/选中工作区的会话与交付物,`src/lib/workspace-api.ts`;侧栏不再平铺工作区,改用**一行切换器 + 下拉菜单**(`src/features/workspace/workspace-switcher.tsx`:触发器显示当前工作区,菜单里切换/带会话数/「添加工作区…」「管理工作区…」,底部沙盒边界提示;「管理工作区」弹窗就地重命名/删除,默认工作区不可删),会话区只列**当前工作区**的会话(标题「<工作区> 的会话」),归属为空或指向已删工作区的会话收进「未分组」一段,搜索时改为扁平结果,URL `?workspace=<id>` 是当前工作区唯一真源——失效 id 自动回落默认/第一个;默认工作区由系统维护「可改名不可删」,删除工作区会级联清掉其交付物、会话保留并落「未分组」)、`/outbox`(事件队列运维:计数/过滤/人工重放,`src/lib/outbox-api.ts`,同源走 `/api`)、`/connectors`(连接器与 MCP 预设:OAuth 授权、凭证状态、工具目录;侧栏入口)、`/mcp`(旧直链兜底:MCP 注册表实际内嵌在 `/connectors`,本页只在旧书签与 OAuth 回跳时用)、`/memory`(记忆:统计/检索/写入/复核)、`/skills`(技能包上传、技能库、我的上传)、`/usage`(用量:今日/本月 token、按模型分布、配额)、`/evals`(评测质量工作台:总览/运行详情/跨运行对比/数据集/基线门禁,读 eval-service,失败回落静态快照,`src/lib/eval-api.ts`)、`/admin`(管理台,仅 `role=admin`:账号/审计/成本页签)、`/about`(关于页)、`/oauth/authorize`(OAuth 2.1 授权同意页,实现 re-export 自 `features/auth`)、旧 `/landing` 深链(跳转到独立官网 `apps/site`)、`/login`(独立登录页,`src/pages/login.tsx`,不套站点布局:token 模式邮箱+密码登录/创建账号/粘贴令牌联调);各页面共用 `src/lib/http.ts`(统一错误契约 + 请求封... (line truncated to 2000 chars)
- **品牌标识在 `apps/web/src/components/brand/logo.tsx`**:官方几何**内联**成组件(不引外部图片 → 只有一份来源);
  按尺寸分工:`BrandChip` 用官方 `favicon.svg` 几何(小尺寸下云镂空占比更大,24~32px 才读得出)+ 夜空底;
  `BrandMark` 用官方 `logo-mark.svg` 纯图形供大尺寸装饰位;控制台/官网用
  `BrandTile`(靛蓝方块 + 白色月云)与 `BrandLockup`(标识牌 + 无衬线产品名)。字标 `BrandWordmark` 是衬线小写,
  **把 `moon` 的两个 o 做成月相**(满月 + 月牙)——设计动作只花在这一处,其余字母单一墨色:
  试过的"某词加粗+渐变"是最容易读成机器生成的套路,已弃;月牙也用遮罩挖圆做厚,细牙小尺寸会看成细环。
  品牌变量 `--logo-moon` 定义在 `apps/web/src/index.css`(亮色取品牌暖玫瑰,暗色取官方月光米),
  字标月相与标识共用该色,形成呼应。
- **`packages/design`**:组件样式是普通 CSS + `bd-` 前缀 BEM 语义类名(如 `.bd-button--primary`),颜色/圆角/字体只读 `--bd-*` 令牌;组件源码里**不使用** Tailwind 工具类。
- **Python**:ruff 统一 lint + format,目标版本 3.12、line-length 88;lint/format 配置唯一真源是根 `pyproject.toml` 的 `[tool.ruff]`,各项目不再重复声明。
- **仓库级规范**:`.editorconfig` 统一 UTF-8/LF/缩进;`.githooks/` 在提交时校验 Conventional Commits 并格式化暂存文件(安装:`npm run hooks:install`,`npm install` 会自动执行);格式不参与 review,由 `npm run format:check` 与 CI `format-check` 判红。

## 关键机制(改代码前必读)

- **`@beauty/source` 源码直连条件**:包 `exports` 中的 `@beauty/source` 条件指向 `src/`,由 `tsconfig.base.json` 的 `customConditions` 与 `apps/web/vite.config.ts` 的 `resolve.conditions` 启用——workspace 内包间引用直接消费源码,改组件即时生效、无需先构建;仓库外/发布走 `dist/`。两条路径共用同一份源码。
- **共享 venv**:uv workspace 全仓库只有一份 `.venv`(仓库根)和一份 `uv.lock`(提交 git)。Python 依赖任何变更后必须 `npx nx run <项目>:sync`。uv 默认缓存(`~/.cache/uv`)在受限环境(如 agent 沙箱)不可写时,改用仓库本地缓存:`export UV_CACHE_DIR="$PWD/.uv-cache" UV_PYTHON_INSTALL_DIR="$PWD/.uv-python"`。**注意**:`uv run` 按当前项目的 dev group 精确同步共享 venv,其他项目 dev group 的包会被剪掉——测试需要的依赖(`pytest-asyncio`、`aiosqlite` 等)必须写进**本项目**的 `[dependency-groups].dev`,不能指望兄弟项目替你装。需要一次装齐全仓 dev 依赖时用 `npx nx run agent-orchestrator:sync --args="--all-packages --all-groups"`(`scripts/dev.sh` 启动前会自动这么做;`aiosqlite` 供测试与 SQLite 覆盖库使用,默认 Postgres 路径用主依赖 `asyncpg`)。
- **uv workspace members 是显式清单**:根 `pyproject.toml` 的 `members` 不能用 glob(`apps/`、`packages/` 下混有 npm 项目,glob 会命中无 `pyproject.toml` 的目录导致 uv 报错);新 Python 项目需登记 members + dependencies + `[tool.uv.sources]` 后 `npx nx run <项目>:sync`。
- **数据访问走仓储**:业务查询经 `database.repository`(`AccountRepository` 自动带 account_id、
  跨账号一律 404 不泄漏存在性、404 的 details 键名由 `id_detail_key` 声明以保持各服务既有契约);
  **仓储不提交**——事务边界只由 `session_scope`(HTTP 一请求一事务)或 `UnitOfWork`(脚本/worker/测试)负责。
  **全部服务已收敛**;复杂查询以显式命名方法留在各自仓储(如知识库 `searchable_rows`、
  orchestrator `next_seq`/`list_for_run`),不藏进通用抽象。
- **跨服务事件走 outbox**:`events.outbox` 保证"状态改了事件一定发、事务回滚事件一定不发"——
  投递是**至少一次**,消费方必须用 `events.outbox.mark_processed` 按事件 id 去重;
  失败按 `backoff_seconds` 退避,超 `max_attempts` 落 `failed` 留痕(不静默丢)。
  orchestrator 侧开关:`OUTBOX_ENABLED`(记录+dispatcher)与 `KNOWLEDGE_INGEST_ENABLED`(交付物自动入库);
  运维面 `/api/v1/outbox/*`(列表/计数/单条重放/批量重放,账号隔离;未启用时 409 `outbox.disabled`)。
- **Postgres 集成测试需要 Docker 或现成实例**:`packages/database/tests/test_postgres_integration.py`
  优先读 `TEST_POSTGRES_URL`,否则用 testcontainers 起 `postgres:16-alpine`;两者都不可用时**整体 skip 并打印原因**
  (沙箱里即如此)。
- **测试编排**:`nx.json` 中 `test` 目标 `dependsOn: ["^build"]`,跑测试前会自动构建上游依赖。
  **测试必须自足、零网络**,两道防线缺一不可:`Settings(_env_file=None)` 不读本地 `.env`,
  并**显式钉住所有会连外部的开关**(`llm_enabled`/`tools_enabled`/`outbox_enabled` 等)——
  **Nx 会把项目 `.env` 注入任务环境,环境变量优先级高于 `_env_file=None`**;
  只做前者时 `npx nx test` 会真的调用模型网关(直跑 `uv run pytest` 却正常,极难察觉:
  表现为测试变慢十倍、桩路径断言莫名失败、还烧真实 token)。
- **vitest workspace 模式**:根 `vitest.config.mts` 收集各项目的 vitest/vite 配置;`apps/*` 以各自的 `vitest.config.mts` 为准。

## 文档

文档分三类，**先判类型再动笔**——混装是文档腐化的根源：

| 类型   | 位置                 | 写什么                                 | 不写什么                                          |
| ------ | -------------------- | -------------------------------------- | ------------------------------------------------- |
| 生成物 | `docs/reference/`    | 工具目录、配置项、HTTP 端点、迁移清单  | **禁止手改**；由 `scripts/gen-docs.py` 从源码产出 |
| 契约   | `docs/contracts/`    | 状态机、不变量、错误码、边界与残余风险 | 不写「落地位置」「实施记录」「实测 N passed」     |
| 指南   | `docs/guides/`       | 怎么加一个服务/工具/迁移（可照做）     | 不写设计权衡                                      |
| 运维   | `docs/operations/`   | 部署/观测/安全/发版/排障               | 不写产品设计                                      |
| 决策   | `docs/decisions/`    | 一个 ADR 一条：背景/选项/结论/后果     | 不写实现细节                                      |
| 历史   | `CHANGELOG.md` + git | 发生了什么                             | 不进 `docs/`                                      |

**硬规则：**

1. **手写文档不写行号**。只写符号名（如「`catalog/registry.py` 的 `TOOLS`」），不写 `:123`。重构拆包会让行号整体失效——2026-12 清理时 `catalog.py` 拆成 `catalog/` 就让 54 处行号一次全废。`scripts/checks/docs-drift.cjs` 第 8 项强制此规则。
2. **生成物不手改**。改代码 → `python scripts/gen-docs.py` → 提交生成物。CI 会校验新鲜度（`gen-docs.py --check`）。
3. **一份文档一个真源**。同一机制只在一处详述，其他处链接过去；发现双写就删一处。
4. **过期文档直接删除**，git 历史即归档；删除前把仍成立的待办迁进 `docs/roadmap.md`（见 `refactoring-playbook.md` §12.3）。
5. **代码侧 `README.md` 写「怎么用/怎么配」，`docs/contracts/` 写「为什么这样设计」**，两者互链不互抄。

```sh
python scripts/gen-docs.py            # 刷新 docs/reference/
python scripts/gen-docs.py --check    # 只校验新鲜度（CI 同款）
node scripts/checks/docs.mjs            # 全量文档门禁
```

## 禁止事项

- 不要手动编辑生成物与缓存:`node_modules/`、`dist/`、`out-tsc/`、`doc_build/`、`.venv/`、`.uv-cache/`、`.uv-python/`、`.cache/`、`.nx/`、`reports/`、`coverage/`、`.playwright-mcp/`。
- `uv.lock`、`package-lock.json` 只能通过对应包管理命令更新,不要手改。
- 各服务目录下的 `.env` 被 git 忽略且由 pydantic-settings 运行时读取,不要提交密钥或覆盖它。

## 修改后的验证清单

- **TS/React 代码**:`npx nx typecheck <项目>` + `npx nx test <项目> -- --run` + `npx nx lint <项目>`;改动包公共 API 时再 `npx nx build <项目>`。
- **Python 代码**:`npx nx lint <项目>` + `npx nx format <项目>`;`common`/`database`/`events`/`evalkit`/`agent-orchestrator`/`llm-gateway`/`connector-service`/`knowledge-service`/`account-service`/`workspace-service`/`tool-service`/`eval-service`/`blog-service` 另跑 `npx nx test <项目>`。
- **模型/迁移(易踩坑)**:改 ORM 表结构必须配 alembic 迁移——服务默认 `AUTO_CREATE_TABLES=false`,
  而测试走 `create_all` 会自动建表,**缺迁移在测试里看不出来、真实库上直接 500**;
  本地默认库是 compose Postgres(每服务独立库),`scripts/migrate-local.sh` 在 dev 启动前自动升级;
  SQLite 覆盖库(测试/离线时显式改 `<PREFIX>__DATABASE_URL`,见 `docs/local-dev.md` §7.1)同样自动升级并按需「收养」;
  改完在服务目录内跑 `uv run alembic check` 确认模型与迁移一致。
- **依赖变更**:Python 先 `nx run <项目>:add/remove` 再 `nx run <项目>:sync`;JS 改 `package.json` 后根目录 `npm install`。
