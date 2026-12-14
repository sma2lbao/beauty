# web

beauty moon 的 Web 端（包名 `@beauty/web`）：工作区内的会话页 + 工作区中心 + 运行控制台 + 知识库 / 事件队列 / 账号。React + TypeScript SPA，位于
monorepo 的 `apps/web` 目录下，由 npm workspaces 管理、Nx 识别。

## 技术栈

| 类别 | 选型                                                                  |
| ---- | --------------------------------------------------------------------- |
| 框架 | React 19 + TypeScript                                                 |
| 路由 | react-router v8（`BrowserRouter` + 嵌套路由）                         |
| 数据 | @tanstack/react-query（服务端状态）                                   |
| 状态 | zustand（客户端 UI/看板状态，侧栏偏好持久化）                         |
| 样式 | Tailwind CSS v4（`@tailwindcss/vite` 插件，CSS 变量主题）             |
| 组件 | `@beauty/design`（monorepo 内组件库，源码直连 `packages/design/src`） |
| 测试 | Vitest + Testing Library（jsdom 环境，`vitest.config.mts`）           |
| 构建 | Vite 8                                                                |

## 常用命令

在仓库根目录运行（或 `cd apps/web` 后用 npm run）：

```sh
npx nx dev @beauty/web        # 启动 dev server（默认 5173 端口）
npx nx build @beauty/web      # tsc 类型检查 + vite 生产构建
npx nx preview @beauty/web    # 预览生产构建
npx nx typecheck @beauty/web  # 仅类型检查
npx nx test @beauty/web       # vitest + Testing Library 单测
```

## 部署（Vercel 静态托管 + 公网 API 网关）

`app.beautymoon.cn` 现在是「Vercel 托管 `apps/web` 的 Vite 产物」这一形态，要同时解决两件事：
**页面回退**（深链不 404）与 **`/api/*` 同源门面**（SPA 只访问 `/api/*`，session 模式由 API 网关注入 Bearer 再转发）。
两者都在本目录的 `vercel.json` 里，缺回退时的线上表现是：`/` 返回 200，而 `/login` 等深链由 Vercel
边缘直接 `404 NOT_FOUND`（响应头 `x-vercel-error: NOT_FOUND`）。

### 1. Vercel 项目设置

| 设置             | 值                                                                                                                                               |
| ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| Root Directory   | `apps/web`                                                                                                                                       |
| Framework Preset | Vite                                                                                                                                             |
| Build Command    | `npm run build`（= `tsc --noEmit && vite build`；依赖由仓库根安装）                                                                              |
| Output Directory | `dist`                                                                                                                                           |
| 环境变量         | `VITE_AUTH_MODE=session`、`VITE_SITE_URL=https://site.beautymoon.cn`（仓库里 `apps/web/.env.production` 已写死默认值，面板不配也不会回退 token） |

Vercel 上必须用 `session` 模式（见 `.env.example`）：`token` 模式直连 `/account-api`、`/workspace-api`、
`/knowledge-api` 三个服务，而 `runs`/`conversations` 仍走 `/api/*`，等于把三个后端都摊到公网，不推荐。

仓库里提交了 `apps/web/.env.production`（`VITE_AUTH_MODE=session`、`VITE_SITE_URL`），所以 `vite build`
即使面板没配环境变量也会按 `session` 构建。**注意本地用 Nx 构建时**：`npx nx build @beauty/web` 会被
Nx 把 `apps/web/.env`（gitignored，本地 `token`）注入成进程环境变量，而进程环境变量优先级高于
`.env.production`，于是产物会退回 `token`。要本地验证生产产物，直接用
`cd apps/web && npx vite build`（Vite 的 mode 文件优先级高于 `.env`），或临时挪走 `.env`。

### 2. `vercel.json`

```json
{
  "rewrites": [
    {
      "source": "/api/:path*",
      "destination": "https://api.beautymoon.cn/api/:path*"
    },
    { "source": "/(.*)", "destination": "/index.html" }
  ]
}
```

- **顺序有意义**：`/api/*` 先整体代理到 API 网关，其余路径才走 SPA 回退；静态文件（`/assets/*`、
  `/favicon.svg`）先命中文件系统，回退不会遮蔽它们。
- `api.beautymoon.cn` 是当前 API 网关公网入口（Caddy → `api-gateway:8007`，`/api` 前缀原样透传）；换部署域名时只需改这一处，并同步 `deploy/tencent/.env` 的 `API_HOST` 与各 `*__AUTH_ISSUER`。
- 还没部署 API 网关时只保留第二条 catch-all，否则 `/api/*` 会因目标不可达返回 5xx。
- API 网关的公网入口必须保留 `/api` 前缀并透传流式响应（见下）。

### 3. API 网关侧要求

- 公网 HTTPS，反代到 API 网关(:8007)，`/api` 前缀原样保留，**不能缓冲**响应（SSE 依赖 chunked 透传）。
- 环境变量：`API_GATEWAY__APP_ORIGIN=https://app.beautymoon.cn`（OAuth 回跳等绝对地址都拼它）、
  `API_GATEWAY__COOKIE_SECURE=true`、`API_GATEWAY__SESSION_SECRET=<随机长密钥>`、
  `API_GATEWAY__INTERNAL_SECRET=<与 account-service 一致>`，以及各上游 `API_GATEWAY__*_BASE_URL`。
- 浏览器侧无跨站问题：Vercel 的 rewrite 是服务端转发，Cookie（无 Domain 属性）落在 `app.beautymoon.cn`，
  CSRF double-submit 照常工作。

### 4. 已知边界

- **SSE 必须实测**：`/api/v1/conversations/{id}/messages/stream` 要连续穿过 Vercel 边缘代理，上线前确认
  首个 token 延迟与长连接是否被截断/缓冲；一旦被截断，把 `app.*` 换回 `deploy/web` 的 nginx
  （`try_files` 回退 + `/api` 同源反代，`proxy_buffering off`）。
- 大附件下载（`/api/files/*`、`/api/v1/attachments/*`）经边缘代理可能受限，必要时改直链对象存储。
- Vercel Hobby 计划禁止商业用途，正式环境用 Pro 或改回自托管 nginx。

## 目录结构

```
apps/web/
├── index.html
├── vite.config.ts              # react + tailwindcss 插件，@ -> src 别名
├── vitest.config.mts           # vitest 配置（jsdom 环境，复用 @ 别名）
├── eslint.config.mjs           # web 局部规则：体量（源 400 / 测试 500）与分层边界
└── src/
    ├── main.tsx                # 入口：QueryClientProvider + BrowserRouter
    ├── app.tsx                 # 路由表（SiteLayout 嵌套布局，页面级 lazy）
    ├── index.css               # Tailwind v4 主题 + 控制台 --ha-* 令牌
    ├── vitest.setup.ts         # 测试 setup：jest-dom 匹配器 + cleanup
    ├── components/             # 跨页共享与外壳，不放业务域组件
    │   ├── console/            # 控制台外壳（layout / sidebar / topbar / status-bar）+ 通用原语（ui / dialog / use-dismissable / markdown / diff-view / button-class）
    │   ├── layout/             # 官网页头、页脚、站点布局
    │   ├── brand/              # 品牌标识（官方几何内联）
    │   └── auth-guard.tsx 等   # 路由守卫、重定向、route fallback
    ├── features/               # 业务域（20 个）：组件 + use-<domain>-model.ts 数据层
    │   ├── chat/  runs/  sandbox/  workspace/  settings/  sidebar/  mcp/
    │   ├── command-palette/  knowledge/  outbox/  changes/  usage/  admin/
    │   └── memory/  skills/  artifacts/  auth/  notifications/  connectors/  evals/
    ├── lib/                    # 取数与协议层：*-api 客户端、presentation 格式化、query-keys、http、sse
    ├── stores/                 # zustand：UI 偏好、任务看板选中/筛选
    └── pages/                  # 路由页面，只做组装（PageHeader + 子面板），不直接取数
        ├── chat.tsx  runs.tsx  workspace.tsx  changes.tsx  knowledge.tsx
        ├── outbox.tsx  settings.tsx  memory.tsx  skills.tsx  usage.tsx  login.tsx
        └── evals.tsx  eval-run.tsx …

测试文件与源码同目录（*.test.ts / *.test.tsx），覆盖 features、组件外壳、lib 与页面组装。
```

## 工作区与会话（交互契约）

交互参照 dsh（DeepSeek Harness）的「工作区 / 会话」模型：**会话必须归属于某个工作区**（服务端也强制：不传工作区时落账号默认工作区）。

- `?workspace=<id>` 是当前工作区的**唯一真源**（`src/lib/workspace-selection.ts` 的 `useWorkspaceSelection`）：URL 没带时用默认工作区补上并 `replace` 回 URL；切换工作区会清掉当前会话/新建标记。
- `/`：会话页。`/?workspace=<id>&conversation=<id>` 打开某段会话，`/?workspace=<id>&new=1` 直接进新会话输入态；新会话空态里可以「选择工作区」，文案提示「会话将保存在「X」中」。
- `/workspace`：工作区中心。左侧工作区清单（每行有 `⋯` 菜单可重命名 / 删除）内联新建表单，右侧是选中工作区的会话、交付物与产物预览；`/workspace?new=1` 会展开并聚焦新建工作区表单。
- 侧栏不再平铺工作区，改用**一行切换器 + 下拉菜单**（`src/features/workspace/workspace-switcher.tsx`）：触发器显示当前工作区，点开菜单即可切换（带会话数与当前项对勾）、「添加工作区…」「管理工作区…」，底部提示沙盒边界；「管理工作区」弹窗内就地重命名 / 删除（默认工作区不可删）。会话区只列**当前工作区**的会话（标题「<工作区> 的会话」），归属为空或指向已删工作区的会话收进「未分组」一段；搜索时改为扁平结果。
- 工作区生命周期：默认工作区由系统维护（`is_default`，可改名、不可删除）；删除工作区会级联清掉该工作区的交付物，但会话不跨服务级联删除——它们保留并落「未分组」，URL 上失效的 `?workspace=` 由 `useWorkspaceSelection` 自动回落到默认 / 第一个工作区。

## 侧栏信息层级与命令面板（交互契约）

侧栏只回答两件事:「我现在能去哪」和「我最近的会话」,其余入口不常驻:

- **主导航三项**:工作台 / 任务编排 / 变更 —— 每个会话都会碰的入口直接铺开,不用多一次点击。
- **「更多」弹层**（`src/features/sidebar/more-nav.tsx`）:资源组（知识库 / 记忆 / Skills / 连接器）与管理组（用量 / 事件队列）收在弹层里;当前路由落在弹层中时触发器亮激活点,选完一项自动收起。
- **账户菜单**（`src/features/sidebar/sidebar-footer.tsx`）:设置与官网挂在底部账户卡片上,不再和导航重复;`/workspace` 页从桌面侧栏移除（切换器菜单里的「管理工作区…」是入口）,移动端仍保留。
- **⌘K 命令面板**（`src/features/command-palette/`）:按标题搜页面、按关键词搜会话（`conversationsApi.page({ q })`）、直达三个动作（新建会话 / 新建工作区 / 切换侧栏）;↑↓ 选择、回车执行、Esc 关闭、`aria-activedescendant` 播报选中项。桌面品牌行与移动端顶栏的放大镜是它的可视入口,快捷键监听挂在 `ConsoleLayout` 上,侧栏隐藏时同样可用。

页面入口只在 `src/features/sidebar/nav-data.tsx` 定义一份:侧栏、移动端顶栏与命令面板都从这份数据派生,新增页面时不要各写一份。

## 约定

- **路径别名**：应用内用 `@/` 指向 `src/`（vite.config.ts 与 tsconfig.json 保持同步）。
- **组件来源**：基础组件（Button / Card / Input / Textarea / Select / Tag / Spin / Empty 等）
  统一从 `@beauty/design` 引用，本地不再维护 shadcn/ui 副本；需要新组件时先在
  `packages/design` 补齐（含单测与文档），再到 web 消费。
- **结构边界**：业务组件放 `src/features/<domain>/`，`src/components/` 只收跨页共享与外壳；
  页面（`src/pages/`）只做组装，不直接写 `useQuery`/`useMutation`，取数在
  `features/<domain>/use-<domain>-model.ts`。新增页面的路由仍走 `src/app.tsx` 的页面级 lazy。
- **体量与分层**：`apps/web/eslint.config.mjs` 对源文件 400 行（测试 500）与两条边界
  （`features/**` 不得 import `@/pages`、console 通用原语不得 import `@/features`）出告警；
  阈值不达标时应拆分而不是加 `eslint-disable`。
- **数据请求**：`@tanstack/react-query` + `src/lib/query-keys.ts` 的 key 工厂；`src/lib/*-api.ts`
  负责请求与响应映射，界面只消费对应的 `use-<domain>-model`。
- **主题**：色板与设计令牌由 `@beauty/design/tailwind.css` 提供，控制台令牌来自
  `@beauty/design/console-theme.css`（亮/暗双主题，`:root` 亮色 / `.dark` 暗色，未保存偏好时跟随系统）；
  顶栏/页头与公开页提供主题切换按钮，显式偏好写入 localStorage（`beauty-theme`），
  `index.html` 内联脚本在首帧前套用，避免闪屏。
- **测试**：页面与 features 测试用 `vi.mock` 打桩对应的 `use-<domain>-model` 或 `@/lib/*-api`
  （成功 / 失败 / 挂起），不依赖真实延时；组件测试只断言行为与可访问性。
