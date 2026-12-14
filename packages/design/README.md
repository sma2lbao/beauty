<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./docs/public/logo-mono.svg">
    <img src="./docs/public/logo.svg" alt="Beauty Design 标识" width="88">
  </picture>
</p>

# @beauty/design

beauty monorepo 的 Web 端 React UI 组件库,沿用 shadcn/ui 的令牌与设计语言:组件样式是**普通 CSS** + `bd-` 前缀的 BEM 语义类名(`.bd-button`、`.bd-button--primary`),颜色/圆角/字体只读 `--bd-*` 令牌(beauty moon,亮暗双主题),组件源码里不出现 Tailwind 工具类;TypeScript 类型完备。

## 消费形态

| 场景                 | 解析到                                            | 说明                                                                                                                                                                                                      |
| -------------------- | ------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 仓库内(workspace 包) | `exports["."]["@beauty/source"]` → `src/index.ts` | 消费方打包器直接编译源码,改组件即时生效,**不需要先构建**。工具链需声明同名条件:TS `customConditions: ["@beauty/source"]`、Vite `resolve.conditions`、Rspress `conditionNames`(见 `apps/web` 与文档站配置) |
| 仓库外 / 发布        | `main` / `module` / `types` → `dist`              | 由 `nx build @beauty/design` 产出:`tsc` 原样 emit 合法 ESM(相对导入带真实 `.js` 后缀),`node` 也能直接 `import`                                                                                            |

两条路径共用同一份源码:条件命中就用源码,否则落到 `dist`,所以"仓库内开发"与"打包发布"互不影响。

## 样式的两条消费路径

按宿主是否使用 Tailwind 二选一。

### A. 宿主不引入 Tailwind(任何打包器)

在应用入口引入样式入口即可(`@import` 链由你的打包器内联,不需要额外构建步骤):

```tsx
// 应用入口(如 src/main.tsx)
import '@beauty/design/styles.css';
```

`styles.css` 是一个 CSS 入口:令牌 + 全部组件 CSS,**零 Tailwind**——没有 preflight,也不会改动宿主的任何全局样式。链内的 `@import` 由你的打包器内联(Vite / webpack / Next / Rspack);宿主可以是纯 CSS、CSS Modules、CSS-in-JS 或任何其它方案。

### B. 宿主使用 Tailwind CSS v4

```css
/* src/index.css */
@import 'tailwindcss';
@import '@beauty/design/tailwind.css';
```

这个入口在令牌与组件 CSS 之外,多一层 `@theme` 映射:把 `--bd-*` 暴露成 Tailwind 主题变量,于是你可以直接用 `bg-primary`、`text-muted-foreground`、`rounded-md` 等工具类写业务样式,并自动跟随令牌换肤。

控制台类宿主(web / site / desktop)可再引 `@beauty/design/console-theme.css`,拿到统一的控制台灰阶 + 靛蓝主色(`--ha-*` 与对应的 `--bd-*` 覆盖,亮暗双主题,`:root` 亮色 / `.dark` 暗色);它必须排在 `tailwind.css` 之后。

### 覆写组件样式

组件样式是未分层、单类(0,1,0)选择器,宿主在库之后引入、或提高特异性即可覆盖:

```css
.page .my-btn {
  padding: 0 24px;
}
```

需要绝对优先级(含盖过 Tailwind 工具类)时用 `@layer` 让位:

```css
@layer theme, base, bd, components, utilities;
@import '@beauty/design/styles.css' layer(bd);
```

完整的类名表与三种覆写写法见文档站「样式与覆写」。

### 暗色模式

令牌默认是亮色(`:root`),在任意祖先节点(通常是 `html`)添加 `dark` class 即切到暗色;`console-theme.css` 同样是 `:root` 亮色、`.dark` 暗色。

### 主题定制

覆盖 `--bd-*` 变量即可(见文档站「主题定制」)。不要在宿主里依赖 `--primary`、`--background` 这类未加前缀的名字:那是宿主的命名空间,组件库既不读也不写。

## 标识与品牌资源

标识是「组件瓦片 + 月牙 + 星芒」:瓦片圆角取 `--bd-radius` 的比例,渐变取自品牌色相(玫瑰 → 紫),月牙与星芒用白色墨迹(对渐变两端对比度 3.93:1 / 6.61:1)。三份资源都在 `docs/public/`,由文档站以根路径提供,README 与文档站共用同一份。

| 文件                        | 用途                 | 说明                                                  |
| --------------------------- | -------------------- | ----------------------------------------------------- |
| `docs/public/logo.svg`      | 导航栏、README       | 渐变瓦片版,墨迹包围盒 86×81,任意尺寸缩放都保持居中    |
| `docs/public/logo-mono.svg` | 需要与文字同色的场景 | 透明底单色字形,墨色随 `prefers-color-scheme` 自动切换 |
| `docs/public/favicon.svg`   | 浏览器页签(16px 起)  | 留白更少、月牙更粗的小尺寸优化版,几何与标识同源       |

## 文档站(Rspress)本地开发

```bash
npm run docs:dev -w @beauty/design
```

## 部署到 Vercel（纯静态文档站）

文档站是独立 Vercel 项目：output 为纯静态文件，没有 Serverless Function、没有 rewrite；构建命令覆盖 Vercel 对 Nx 的自动探测。

| 设置             | 值                                                                                     |
| ---------------- | -------------------------------------------------------------------------------------- |
| Root Directory   | `packages/design`（只能在 Dashboard / CLI 的项目设置里设，`vercel.json` 无此字段）     |
| Framework Preset | `Other`                                                                                |
| Build Command    | `npm run docs:build`（覆盖 Nx 探测出的 `npx nx build @beauty/design`）                 |
| Output Directory | `doc_build`                                                                            |
| Install Command  | 默认（Vercel 在仓库根安装 npm workspace 依赖，与 `apps/web` 一致；不要改成只装本目录） |
| 环境变量         | 无                                                                                     |

本目录的 `vercel.json`：

```json
{
  "$schema": "https://openapi.vercel.sh/vercel.json",
  "framework": null,
  "buildCommand": "npm run docs:build",
  "outputDirectory": "doc_build",
  "cleanUrls": true
}
```

- `"framework": null` 就是 Dashboard 的 Framework Preset「Other」：官方文档注明 _To select "Other" as the Framework Preset, use `null`_；`vercel.json` 里的 `buildCommand` / `outputDirectory` 会覆盖 Dashboard 与自动探测（`.md` 文档：_This value overrides … in Project Settings_）。
- `buildCommand` 必须显式声明：仓库根有 `nx.json` 与 `@nx/*`，不覆盖时 Vercel 会把 Nx 探测出的 `npx nx build @beauty/design`（组件库 `dist` 构建）当成站点构建命令，产物不是文档站。
- `cleanUrls` 是静态托管能力，不是 SPA 回退：Rspress 输出扁平的 `guide/introduction.html`，不开时 Vercel 只认带 `.html` 的地址，`/guide/introduction` 这类深链直接 404（响应头 `x-vercel-error: NOT_FOUND`）；开启后深链返回 200，带 `.html` 的地址 308 到无扩展名地址。站点没有 catch-all rewrite，`/` 与静态资源仍走文件系统。
- 站点没有环境变量与 Function，`doc_build/` 已被根 `.gitignore` 忽略，仓库里不提交产物。
- 若 Vercel 项目里残留 Nx 自动配置的 **Ignored Build Step**（通常依赖 `nx-ignore`），清空它：本站点不需要按受影响项目跳过构建。

本地复现线上构建：`npm run docs:build -w @beauty/design`，然后 `npm run docs:preview -w @beauty/design` 预览 `doc_build`。

## 构建(发布产物)

```bash
nx build @beauty/design   # 产出 dist:合法 ESM + 类型声明,供仓库外消费/发布
```

`package.json` 的 `files` 已包含 `dist` 与 `src`(后者供 `@beauty/source` 条件和两个 CSS 入口使用)——注意 `.gitignore` 里有 `dist`,没有这个白名单时 `npm pack` 会把 `dist` 一起排除掉。发布前把 `private` 改为 `false` 即可。

## 单元测试

```bash
nx test @beauty/design
```
