# blog-service

博客内容服务(:8010)。文章从 `apps/blog/content/*.mdx` 迁入数据库后,由本服务提供
**公开只读 API** 与**内部管理写 API**;页面渲染仍留在 `apps/blog`(Next.js SSR/ISR),
发布后通过 outbox 事件通知 Next 按 tag 失效缓存。

## 职责边界

- 存:文章(frontmatter + MDX 正文)、标签、系列、修订快照、图片对象元数据;
- 读:列表/详情/相邻文章/标签/系列/归档/RSS、签名预览、图片字节;
- 写:创建、更新、发布、下线、归档、软删、恢复、回滚、签发预览链接、上传图片;
- 不做:页面渲染、评论、后台 UI。

浏览器不直连本服务:公开读经 api-gateway 的 `/api/blog/*` 匿名转发;写接口只允许
带 `X-Internal-Secret` + `X-Account-Id` 的内部调用(api-gateway 的 MCP 工具面)。

## API

公开(`/v1/blog`,网关去掉 `/v1` 前缀):

| 方法 | 路径                           | 说明                                    |
| ---- | ------------------------------ | --------------------------------------- |
| GET  | `/posts`                       | 已发布列表;tag/series/year/lang/q/分页  |
| GET  | `/posts/{slug}`                | 文章详情(含正文)                        |
| GET  | `/posts/{slug}/adjacent`       | 上一篇/下一篇                           |
| GET  | `/tags`                        | 标签与计数                              |
| GET  | `/tags/{tag}/posts`            | 按标签列文章                            |
| GET  | `/series`                      | 系列摘要(按 seriesOrder)                |
| GET  | `/series/{name}/posts`         | 系列内文章                              |
| GET  | `/archive`                     | 按年归档                                |
| GET  | `/feed.xml`                    | RSS 2.0                                 |
| GET  | `/preview/posts/{slug}?token=` | 签名预览:可读草稿/已下线(见下)          |
| GET  | `/media/{key}`                 | 图片字节(不可变缓存,支持 If-None-Match) |

管理(`/v1/blog/admin`,需要内部密钥与账号头):

- `GET /posts`(`status`/`include_deleted`)、`GET /posts/{slug}`、`GET /posts/{slug}/revisions`
- `POST /posts`、`PATCH /posts/{slug}`
- `POST /posts/{slug}/{publish|unpublish|archive|delete|restore}`(body `expected_version`)
- `POST /posts/{slug}/rollback`(body `revision_id` + `expected_version`)
- `POST /posts/{slug}/preview-link` → `{slug,token,url,expires_at}`
- `POST /media`(body `filename`/`content_type`/`content_base64`/`alt?` → 201 `{key,url,...,alt,markdown}`)

写并发用乐观锁:`expected_version` 与库中 `version` 不一致返回 409
`blog.version_conflict`;每次写都落一条修订快照。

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

## 配置(`BLOG__` 前缀)

| 变量                              | 默认                                                            | 说明                                           |
| --------------------------------- | --------------------------------------------------------------- | ---------------------------------------------- |
| `BLOG__DATABASE_URL`              | `postgresql+asyncpg://beauty:beauty@localhost:5432/beauty_blog` | 数据库                                         |
| `BLOG__AUTO_CREATE_TABLES`        | `false`                                                         | 仅测试/离线用                                  |
| `BLOG__INTERNAL_SECRET`           | 空                                                              | 管理接口密钥,必须与网关一致                    |
| `BLOG__SITE_URL`                  | `https://blog.beautymoon.cn`                                    | feed/绝对链接                                  |
| `BLOG__SITE_TITLE`/`_DESCRIPTION` | 见 `core/config.py`                                             | RSS 元信息                                     |
| `BLOG__REVALIDATE_URL`            | 空                                                              | 如 `https://blog.beautymoon.cn/api/revalidate` |
| `BLOG__REVALIDATE_SECRET`         | 空                                                              | 与 Next 路由共享                               |
| `BLOG__PREVIEW_SECRET`            | 空                                                              | HMAC 密钥;空 = 预览关闭                        |
| `BLOG__PREVIEW_TTL_SECONDS`       | `86400`                                                         | 预览链接有效期(60~30 天)                       |
| `BLOG__ARTIFACT_STORE`            | `cos`                                                           | 图片后端:`cos`/`filesystem`(本地回退)          |
| `BLOG__ARTIFACT_ROOT`             | `./.artifacts`                                                  | filesystem 根目录                              |
| `BLOG__ARTIFACT_COS_*`            | 空                                                              | COS 桶/区域/密钥等(必填,同 workspace)          |
| `BLOG__MEDIA_MAX_BYTES`           | `5242880`                                                       | 单图上限(解码后)                               |
| `BLOG__PUBLIC_MEDIA_BASE_URL`     | `http://127.0.0.1:8007/api/blog/media`                          | 管理接口返回的图片地址前缀                     |
| `BLOG__OUTBOX_ENABLED`            | `true`                                                          | 事件投递开关                                   |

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
uv run python -m blog.cli import --content-dir ../../apps/blog/content --account-id <id>
uv run python -m blog.cli import --content-dir ../../apps/blog/content --dry-run
uv run python -m blog.cli export --output-dir /tmp/blog-export
```

导入是幂等 upsert:按 slug 匹配,已存在则跳过(`--update` 覆盖为库中最新内容并升版)。
`--dry-run` 只解析与校验并打印统计;frontmatter 校验规则与
`apps/blog/lib/blog/schema.ts` 对齐。

导入只搬文章文本;正文里引用的本地图片需要另经 `POST /v1/blog/admin/media`
(或 MCP `upload_image`)上传后,再把 Markdown 图片地址换成返回的 `url`。
