# blog-service

博客内容服务(:8010)。文章从 `apps/blog/content/*.mdx` 迁入数据库后,由本服务提供
**公开只读 API** 与**内部管理写 API**;页面渲染仍留在 `apps/blog`(Next.js SSR/ISR),
发布后通过 outbox 事件通知 Next 按 tag 失效缓存。

## 职责边界

- 存:文章(frontmatter + MDX 正文)、标签、系列、专题、修订快照、图片对象元数据;
- 读:列表/详情/相邻文章/标签/系列/专题/归档/RSS、签名预览、图片字节;
- 写:创建、更新、发布、下线、归档、软删、恢复、回滚、签发预览链接、上传图片;专题创建/更新;
- 不做:页面渲染、评论、后台 UI。

浏览器不直连本服务:公开读经 api-gateway 的 `/api/blog/*` 匿名转发;写接口只允许
带 `X-Internal-Secret` + `X-Account-Id` 的内部调用(api-gateway 的 MCP 工具面)。

## HTTP API

> 完整端点清单见 [HTTP 端点](../../docs/reference/api-endpoints.md#blog-service)（从 `create_app().openapi()` 生成）。
> 本节只记**鉴权与错误契约**这类生成物写不出来的东西。

- 公共只读 `/v1/blog/*` 匿名可访问，供 api-gateway 代理；管理写 `/v1/blog/admin/*` 需内部密钥 + 账号头。
- 预览链接用签名 token，不是登录态；软删的文章一律 404。

## 草稿预览

`POST /v1/blog/admin/posts/{slug}/preview-link` 为任意未软删文章签发短时链接:

```json
{
  "slug": "draft-post",
  "token": "1764547200.9f2c…",
  "expires_at": "2026-12-01T00:00:00Z",
  "url": "https://blog.beautymoon.cn/posts/draft-post?preview=1764547200.9f2c…"
}
```

- token = `{exp}.{HMAC-SHA256(preview_secret, "blog-preview:{slug}:{exp}")}`,签名绑定 slug,
  拿 A 文章的 token 读 B 文章返回 403 `blog.preview_token_invalid`;过期同为 403,
  details 带 `expired: true`。
- 公开接口 `GET /v1/blog/preview/posts/{slug}?token=` 返回完整正文(含 draft/archived),
  软删文章仍 404。`BLOG__PREVIEW_SECRET` 留空时管理面与公开面都返回 503
  `blog.preview_disabled`(fail closed)。
- Next 的 `/posts/[slug]?preview=` 以 `no-store` 直取预览接口,渲染「预览模式」横幅并
  `robots: noindex`,不加载上一篇/下一篇;feed、sitemap 与公开列表不受影响。

## 专题

专题是「一本书」:独立实体 `blog_topics`(slug/title/subtitle/description/intro/cover/status/kind/source),
章节通过文章字段 `topic` + `topicOrder`(可选 `topicPart`、`sourceUrl`)归属专题。
章节仍是普通文章,公开列表/标签/归档/RSS 都包含;首页前端单独呈现。

- 公共读:`GET /v1/blog/topics`、`/topics/{slug}`、`/topics/{slug}/posts`;
- 管理写:`GET/POST /v1/blog/admin/topics`、`GET/PATCH /v1/blog/admin/topics/{slug}`
  (PATCH 必带 `expected_version`;`status=archived` 即公开面隐藏);
- 来源与许可:专题级 `source{title,url,author,license,licenseUrl,repo}`,章节级 `sourceUrl`;
- 排序:章节按 `topicOrder`;`topicPart` 相同的章节成组,组间按组内最小章节序。

批量导入外部文档(官方文档转载/翻译、书籍伴读):

```sh
cd services/blog-service
uv run python -m blog_service.cli import-topic --dir /path/to/fastapi --dry-run
uv run python -m blog_service.cli import-topic --dir /path/to/fastapi            # 全部草稿
uv run python -m blog_service.cli import-topic --dir /path/to/fastapi --publish  # 发布
uv run python -m blog_service.cli import-topic --dir /path/to/fastapi --update   # 覆盖已存在章节
```

目录约定:`topic.yml`(元信息,`intro`/`date`/`tags` 是导入器默认值)+ 可选 `intro.mdx` +
章节 `*.md`/`*.mdx`(frontmatter 至少 `title`;可选 `description`/`part`/`order`/`sourceUrl`/`tags`/`date`/`slug`/`draft`)。
子目录名会作为 `topicPart`。导入是幂等 upsert,不写 outbox。

## 图片上传

`POST /v1/blog/admin/media` 接收 Base64 JSON(与 workspace-service 的对象接口一致):

```json
{
  "filename": "diagram.png",
  "content_type": "image/png",
  "content_base64": "iVBORw0…",
  "alt": "架构示意图"
}
```

- 允许 `image/png|jpeg|gif|webp`,并校验文件头魔数;大小上限 `BLOG__MEDIA_MAX_BYTES`
  (默认 5MB),超限 413 `blog.media_too_large`。`content_type` 容忍
  `IMAGE/PNG; charset=binary` 这种客户端写法,文件名会被净化。
- 对象经 `common.artifacts.ArtifactStore` 落盘(key `media/{uuid}.{ext}`),
  元数据写 `blog_media`;返回 `{key,url,filename,content_type,size_bytes,sha256,alt,markdown}`,
  `url` 由 `BLOG__PUBLIC_MEDIA_BASE_URL` 拼出。
- `markdown` 是可直接贴进正文的 `![alt](url)`(alt 缺省用文件名,方括号/反斜杠已转义);
  前端把 `title` 渲染为图注,所以想加说明也可以写 `![alt](url "图注")`。
- 公开读取 `GET /v1/blog/media/{key}` 校验 key 格式与未软删,返回
  `Cache-Control: public, max-age=31536000, immutable`、`ETag: "<sha256>"`、
  `X-Content-Type-Options: nosniff`,命中 `If-None-Match` 返回 304。
- 默认后端是腾讯云 COS(代码默认值与 `deploy/docker-compose.yml` 默认值一致),
  需配齐 `BLOG__ARTIFACT_COS_BUCKET/REGION/SECRET_ID/SECRET_KEY`;缺项启动即失败,
  不会静默退回本地磁盘。
- 本地开发没有 COS 凭据时,在 `.env` 显式设 `BLOG__ARTIFACT_STORE=filesystem`
  (`services/blog-service/.env.example` 即此配置);compose 的 `blog-artifacts`
  卷只服务这个回退场景。

## 配置（`BLOG__` 前缀）

> 完整字段、类型与默认值见 [配置目录](../../docs/reference/config-catalog.md#blog-service)（从 `core/config.py` 生成，永远与代码一致）。
> 本节只记**必须知道的**：哪些开关会改变行为、哪些默认值在生产必须覆盖。

生产必须覆盖：

- `BLOG__DATABASE_URL`：本地默认指向 compose Postgres，生产用基础设施机地址；
- `BLOG__AUTH_ENABLED=true` 时需配 `BLOG__AUTH_ISSUER` 指向 account-service；
- 密钥类（`*_SECRET`、`*_KEY`、`*_TOKEN`）默认留空，只从环境变量注入，不写进仓库。

## 命令

```sh
npx nx run blog-service:serve   # uvicorn :8010
npx nx test blog-service        # pytest(aiosqlite,零网络)
npx nx lint blog-service
npx nx run blog-service:sync
```

迁移:改模型必须配 alembic 版本,生产 `AUTO_CREATE_TABLES=false`:

```sh
cd services/blog-service && uv run alembic upgrade head
uv run alembic check
```

## 导入现有 MDX

```sh
cd services/blog-service
uv run python -m blog_service.cli import --content-dir ../../apps/blog/content --account-id <id>
uv run python -m blog_service.cli import --content-dir ../../apps/blog/content --dry-run
uv run python -m blog_service.cli export --output-dir /tmp/blog-export
```

导入是幂等 upsert:按 slug 匹配,已存在则跳过(`--update` 覆盖为库中最新内容并升版)。
`--dry-run` 只解析与校验并打印统计;frontmatter 校验规则与
`apps/blog/lib/blog/schema.ts` 对齐。

导入只搬文章文本;正文里引用的本地图片需要另经 `POST /v1/blog/admin/media`
(或 MCP `upload_image`)上传后,再把 Markdown 图片地址换成返回的 `url`。
