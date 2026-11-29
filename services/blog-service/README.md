# blog-service

博客内容服务(:8010)。文章从 `apps/blog/content/*.mdx` 迁入数据库后,由本服务提供
**公开只读 API** 与**内部管理写 API**;页面渲染仍留在 `apps/blog`(Next.js SSR/ISR),
发布后通过 outbox 事件通知 Next 按 tag 失效缓存。

## 职责边界

- 存:文章(frontmatter + MDX 正文)、标签、系列、修订快照;
- 读:列表/详情/相邻文章/标签/系列/归档/RSS;
- 写:创建、更新、发布、下线、归档、软删、恢复、回滚;
- 不做:渲染、图片上传、评论、后台 UI。

浏览器不直连本服务:公开读经 api-gateway 的 `/api/blog/*` 匿名转发;写接口只允许
带 `X-Internal-Secret` + `X-Account-Id` 的内部调用(api-gateway 的 MCP 工具面)。

## API

公开(`/v1/blog`,网关去掉 `/v1` 前缀):

| 方法 | 路径                          | 说明                                   |
| ---- | ----------------------------- | -------------------------------------- |
| GET  | `/posts`                     | 已发布列表;tag/series/year/lang/q/分页 |
| GET  | `/posts/{slug}`              | 文章详情(含正文)                      |
| GET  | `/posts/{slug}/adjacent`     | 上一篇/下一篇                          |
| GET  | `/tags`                      | 标签与计数                             |
| GET  | `/tags/{tag}/posts`          | 按标签列文章                           |
| GET  | `/series`                    | 系列摘要(按 seriesOrder)              |
| GET  | `/series/{name}/posts`       | 系列内文章                             |
| GET  | `/archive`                   | 按年归档                               |
| GET  | `/feed.xml`                  | RSS 2.0                                |

管理(`/v1/blog/admin`,需要内部密钥与账号头):

- `GET /posts`(`status`/`include_deleted`)、`GET /posts/{slug}`、`GET /posts/{slug}/revisions`
- `POST /posts`、`PATCH /posts/{slug}`
- `POST /posts/{slug}/{publish|unpublish|archive|delete|restore}`(body `expected_version`)
- `POST /posts/{slug}/rollback`(body `revision_id` + `expected_version`)

写并发用乐观锁:`expected_version` 与库中 `version` 不一致返回 409
`blog.version_conflict`;每次写都落一条修订快照。

## 配置(`BLOG__` 前缀)

| 变量                                 | 默认                                            | 说明                          |
| ------------------------------------ | ----------------------------------------------- | ----------------------------- |
| `BLOG__DATABASE_URL`                 | `postgresql+asyncpg://beauty:beauty@localhost:5432/beauty_blog` | 数据库                        |
| `BLOG__AUTO_CREATE_TABLES`           | `false`                                         | 仅测试/离线用                 |
| `BLOG__INTERNAL_SECRET`              | 空                                              | 管理接口密钥,必须与网关一致   |
| `BLOG__SITE_URL`                     | `https://blog.beautymoon.cn`                    | feed/绝对链接                 |
| `BLOG__SITE_TITLE`/`_DESCRIPTION`   | 见 `core/config.py`                             | RSS 元信息                    |
| `BLOG__REVALIDATE_URL`               | 空                                              | 如 `https://blog.beautymoon.cn/api/revalidate` |
| `BLOG__REVALIDATE_SECRET`            | 空                                              | 与 Next 路由共享              |
| `BLOG__OUTBOX_ENABLED`               | `true`                                          | 事件投递开关                  |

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
