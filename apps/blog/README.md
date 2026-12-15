# @beauty/blog

学习博客:Next.js App Router 前端 + blog-service 内容服务。

## 架构

- `apps/blog`:Next.js 服务端渲染层(原静态导出已移除),页面数据全部来自 api-gateway 的 `/api/blog/*`;
- `services/blog-service`:文章/标签/系列/专题/归档的存储与聚合(:8010,库 `beauty_blog`);
- 浏览器不直连 blog-service:所有请求同源经过 api-gateway(`https://api.beautymoon.cn/api/blog/*`);
- 写操作走 blog-service 管理 API / MCP(`POST /api/mcp/blog`),不再改仓库里的 MDX 文件。

## 开发

先起依赖服务(仓库根):

```sh
npm run dev                        # 九个业务服务 + 网关 + web(含 blog-service)
# 或单独:
npx nx run blog-service:serve      # :8010
npx nx run api-gateway:serve       # :8007
npx nx run @beauty/blog:dev        # http://localhost:3001
```

```sh
npx nx run @beauty/blog:build      # next build(SSR 产物,不再导出 out/)
npx nx run @beauty/blog:test
npx nx run @beauty/blog:typecheck
```

### 环境变量

| 变量                     | 默认值                              | 说明                                                                                 |
| ------------------------ | ----------------------------------- | ------------------------------------------------------------------------------------ |
| `BLOG_API_BASE`          | `http://127.0.0.1:8007/api/blog`    | 网关公开读地址;生产设 `https://api.beautymoon.cn/api/blog`                           |
| `BLOG_GATEWAY_BASE`      | 从 `BLOG_API_BASE` 去掉 `/api/blog` | 登录 BFF 调网关 `/api/auth/*` 的根地址;生产设 `https://api.beautymoon.cn`            |
| `BLOG_REVALIDATE_SECRET` | 空(禁用)                            | `POST /api/revalidate` 的共享密钥,必须与 blog-service `BLOG__REVALIDATE_SECRET` 一致 |

## 缓存与失效

- 页面使用 `dynamic = 'force-dynamic'`,构建期不依赖 blog-service(CI 无服务也能 build);
- 数据缓存由 fetch 层负责:列表/详情/专题详情 60s,标签/系列/归档 300s,feed/sitemap 3600s;
- 缓存标签:`blog-posts`、`blog-post:<slug>`、`blog-taxonomy`、`blog-series`、`blog-topics`、`blog-topic:<slug>`、`blog-archive`、`blog-feed`、`blog-sitemap`;
- blog-service 发布/下线后,outbox dispatcher 回调 `/api/revalidate` 精确失效对应标签。

## 路由

- `/`:最新笔记(排除专题章节)、专题、系列、标签;
- `/posts/[slug]`:正文(MDX 在服务端编译,语法高亮与 KaTeX 公式都不进浏览器)、目录、上下篇;
  - 带 `?preview=<token>` 时进入草稿预览:`no-store` 直取预览接口,顶部显示「预览模式」,隐藏上下篇并置 `noindex`;token 由 blog-service 签发、默认 24h 过期;
  - 属于专题时左侧显示全书目录(按部/篇),底部改为专题内上一章/下一章;
- `/topics`、`/topics/[slug]`:专题索引与落地页(封面、导读、来源与许可、章节目录);
- `/tags`、`/tags/[tag]`、`/series`、`/series/[series]`、`/archive`;
- `/mcp`:静态 MCP 操作指引页(端点、客户端配置、工具面与写作流程),导航、页脚、首页与 sitemap 都已挂入口;
- `/login`:博客同源登录页;BFF 调网关登录接口,在博客域名写 host-only `HttpOnly` 会话 Cookie;
- `/private`、`/private/posts/[slug]`、`/private/topics/[slug]`:登录后可见的公开 + 私有内容;
  私有页面与接口统一 `Cache-Control: private, no-store`、`X-Robots-Tag: noindex`;
- `/api/auth/login`、`/api/auth/logout`:同源登录/登出 BFF;`/api/media/[...key]`:私有图片同源代理;
- 私有内容走网关 `/api/blog/private/*`(要求登录会话);公开 `/api/blog/*` 只返回 `visibility=public` 内容;
- `/feed.xml`:转发 blog-service 生成的 RSS;`/sitemap.xml`、`/robots.txt`;
- `/api/revalidate`:发布回调(需密钥)。

## 主题

亮/暗双主题(未保存偏好时跟随系统 `prefers-color-scheme`),页头主题按钮切换,显式偏好写入 localStorage(`beauty-theme`),layout 内联脚本首帧前套用;代码高亮用 shiki 双主题(`github-light-default` / `github-dark-default`),按 `html.dark` 切换。

## 写一篇笔记

内容写入 blog-service(管理 API 需 `X-Internal-Secret` + `X-Account-Id`),不再直接改 `content/`:

```sh
curl -X POST http://127.0.0.1:8010/v1/blog/admin/posts \
  -H 'content-type: application/json' \
  -H 'x-internal-secret: <BLOG__INTERNAL_SECRET>' \
  -H 'x-account-id: <account>' \
  -d '{
    "slug": "my-note",
    "title": "标题",
    "description": "列表页摘要,200 字以内",
    "date": "2026-11-18",
    "tags": ["typescript", "工程化"],
    "series": "TypeScript 进阶",
    "seriesOrder": 1,
    "status": "published",
    "content": "## 小节\n\n正文"
  }'
```

也可以经 MCP 工具(`create_post` / `update_post` / `publish_post`)操作,见 `docs/contracts/blog.md`。

## 通过 MCP 操作(操作指引)

博客 MCP 端点是 `POST /api/mcp/blog`(生产 `https://api.beautymoon.cn/api/mcp/blog`),
`Authorization: Bearer <API Key>`;读工具任意凭证可用,写/管理工具要求账号角色为 `admin`。

- 首次接入先调 `guide` 工具拿完整操作指引(权限、流程、参数、错误处理),再按流程操作;
- 只读:`list_taxonomy` → `list_posts` → `get_post`(只返回已发布文章);
- 新建:`create_post`(缺省草稿)→ `create_preview_link`(可选)→ `publish_post`,
  写操作都用上一步响应里的 `version` 作为 `expected_version`;
- 版本冲突(409)时先 `list_revisions` 取最新 `version` 再重试;`delete_post` 是软删,
  必须传 `confirm_slug`。

完整的工具表与授权边界见 `docs/contracts/blog.md` §6.2。

站点上另有面向读者的 `/mcp` 指引页;工具面变化时两处一起更新(`guide` 工具文本仍是事实来源)。

## 草稿预览

1. 管理面签发链接(需要内部密钥;MCP 对应工具 `create_preview_link`):

   ```sh
   curl -X POST http://127.0.0.1:8010/v1/blog/admin/posts/my-note/preview-link \
     -H 'x-internal-secret: <BLOG__INTERNAL_SECRET>' \
     -H 'x-account-id: <account>'
   ```

2. 打开返回的 `url`(形如 `.../posts/my-note?preview=1764547200.9f2c…`)即可看到未发布正文。
3. `BLOG__PREVIEW_SECRET` 为空时预览整体关闭(503);token 绑定 slug 且过期即 403,重新签发即可。

## 图片

图片经 blog-service 上传到对象存储,响应里的 `markdown`(`![alt](url)`)可直接贴进正文:

```sh
curl -X POST http://127.0.0.1:8010/v1/blog/admin/media \
  -H 'content-type: application/json' \
  -H 'x-internal-secret: <BLOG__INTERNAL_SECRET>' \
  -H 'x-account-id: <account>' \
  -d '{"filename":"diagram.png","content_type":"image/png","content_base64":"iVBORw0…","alt":"架构示意图"}'
```

支持 png/jpeg/gif/webp,默认上限 5MB;公开地址是 `https://api.beautymoon.cn/api/blog/media/<key>`(本地 `http://127.0.0.1:8007/api/blog/media/<key>`),带 immutable 缓存。MCP 工具 `upload_image` 等价,同样返回 `markdown`。

正文图片由 `components/mdx-components.tsx` 的原生 `img` 渲染:限宽 `max-width:100%`、等比缩放;Markdown 的 `"图注"` 会成为 `figcaption`,不弹浏览器原生 tooltip。无需给 `next.config.ts` 配 `remotePatterns`(不走 `next/image`)。

### 导入一个专题(转载/翻译/书籍伴读)

专题目录由 `topic.yml` + 章节 markdown 组成,一条命令建专题并入库(默认草稿):

```sh
cd services/blog-service
uv run python -m blog_service.cli import-topic --dir /path/to/fastapi --dry-run
uv run python -m blog_service.cli import-topic --dir /path/to/fastapi --publish
```

导入后 `/topics`、`/topics/<slug>` 与章节页侧栏会自动出现;单篇章节仍可用 MCP
`create_post`(带 `topic`/`topicOrder`)微调。目录格式见 `services/blog-service/README.md`。

### 从 MDX 导入(一次性)

`content/*.mdx` 作为历史内容保留一个版本,导入命令:

```sh
cd services/blog-service
uv run python -m blog_service.cli import --content-dir ../../apps/blog/content --update
uv run python -m blog_service.cli export --output-dir /tmp/blog-export   # 校验往返
```

## 设计

见 `docs/contracts/blog.md`。
