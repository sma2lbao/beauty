# 学习博客与案例实验室设计

> 状态：已定稿并落地（2026-11-30 增补草稿预览与图片上传，2026-12-01 增补 MCP 操作指引，2026-12-06 增补专题）· 范围：`apps/blog` SSR/ISR、`services/blog-service`、api-gateway 的博客只读代理与博客 MCP；评论后置
> 关联：[architecture.md](../architecture.md)、[hybrid-deployment.md](../operations/hybrid-deployment.md)、[local-dev.md](../local-dev.md)、[mcp-dual-stack.md](mcp-dual-stack.md)、[tool-service.md](tool-service.md)
> 定位：本文是「博客 + 案例实验室」的单一设计稿。历史版本（2026-11-18）曾把博客定为纯静态导出、无后端；2026-11-29 改为 SSR + blog-service + 网关代理，并新增博客 MCP。

## 1. 决策记录

| #   | 决策                                                         | 落地影响                                                                                                                                                       |
| --- | ------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| D1  | 博客做成**独立应用 `apps/blog`**，不塞进 `apps/site`         | 独立 Nx 应用 + 独立 Vercel 项目/子域；内容、构建、发版与官网解耦                                                                                               |
| D2  | 案例项目放**主仓 `labs/`**，每 lab 独立依赖与锁文件          | 不登记根 npm/uv workspace、根 tsconfig 与 Nx；自带 `package-lock.json` / `uv.lock`；可显式单向引用主仓，主仓不得引用 labs；CI 只保留卫生门禁；artifacts 仍忽略 |
| D3  | **本期不做评论**                                             | 不新建 comment-service、不改网关评论面、不动 account-service                                                                                                   |
| D4  | 未来评论**必须登录**，不做匿名                               | 未来契约按「登录写、公开读」设计；当前没有评论代码                                                                                                             |
| D5  | 文章**全部公开**                                             | 无 `visibility` 字段；草稿/归档/软删只在管理面可见                                                                                                             |
| D6  | **暂不改 account-service**                                   | 不新增 scope、不改 introspect；MCP 认证复用现有 API Key/OAuth                                                                                                  |
| D7  | 内容真源迁到 **`services/blog-service`（库 `beauty_blog`）** | `apps/blog` 不再读 `content/*.mdx`，改为构建/渲染期调 API；MDX 正文存库、渲染仍归 Next                                                                         |
| D8  | **不建独立 blog-mcp 服务**，MCP 放进 **api-gateway**         | 新增 `POST /api/mcp/blog`；工具名 `mcp__blog__*`；认证仍由 account-service 完成                                                                                |
| D9  | `apps/blog` 改 **SSR/ISR**（去掉 `output: 'export'`）        | 文章发布不需要重新部署；发布时按 tag 精确失效 ISR 缓存                                                                                                         |
| D10 | **专题是独立实体**，不改 `series` 语义                       | `blog_topics` + 文章 `topic_id/topic_order/topic_part/source_url`；章节仍是普通文章                                                                            |

由 D1–D10 衍生的约束：

- 博客域名 `blog.beautymoon.cn`（子域），官网 `site.beautymoon.cn` 导航保留「博客」入口。
- **浏览器与 Next 服务端都不直连 blog-service**：统一经 api-gateway 的 `/api/blog/*`（匿名只读），管理写与 MCP 经网关认证后转发。
- 写入是「编辑动作」而非「部署动作」：写库成功即可见（受 ISR 缓存窗口影响），不需要 git 提交或重新构建。
- `labs/` 源码纳入版本管理，每个 lab 自带依赖与锁文件，不登记主仓 workspace / Nx、不跑主仓 CI 测试，只受仓库卫生门禁约束；只忽略 `labs/*/artifacts/` 等产物；定位为实验与学习区，生命周期（转正/归档/清理）见 §8.3；案例截图复制到博客自己的 `public/` 后再发布。
- 评论保留设计摘要（§8），但标记「未排期」。

## 2. 目标与非目标

### 2.1 目标

- 用 MDX 记录学习笔记：长文、TIL 短笔记、带可运行案例的实验记录。
- 内容与代码解耦：文章存数据库，发布/下线通过 API 或 MCP 完成；同一套内容同时服务网页、RSS 与 AI 工具。
- 博客独立构建/部署；文章数量增长不影响官网发布。
- 案例项目可在本机快速创建、运行、转正或丢弃；源码入库，每个 lab 自带依赖与锁文件，不登记主仓 npm/uv workspace、根 tsconfig 与 Nx 项目图，不跑主仓 CI 测试，可通过显式依赖单向复用主仓包。
- 为未来评论留出清晰接口，但本期零评论代码、零账号改动。

### 2.2 非目标

- 评论、登录、审核、反垃圾（全部后置）。
- 在线 CMS/可视化编辑器、多作者协作、付费订阅、newsletter。
- 媒体库 UI、图片裁剪/压缩、多图相册（只提供单图上传 API）。
- 博客 i18n（先中文）、全文搜索集群（> 30 篇再评估 Pagefind）。
- labs 项目的部署、发布（release 明确排除 `!@beauty/lab-*` / `!lab-*`）；labs 的依赖不合并进主仓 workspace 与锁文件，也不进入主仓 CI 测试矩阵。

## 3. 架构总览

```text
Browser
├── blog.beautymoon.cn   Vercel: apps/blog (Next 16 App Router, SSR + ISR)
│     └── 服务端 fetch   https://api.beautymoon.cn/api/blog/*
│                        └── api-gateway :8007（匿名只读代理、独立限流 600/min/IP）
│                              └── blog-service :8010（/v1/blog/*，库 beauty_blog）
└── api.beautymoon.cn/api/mcp/blog    AI/工具调用（API Key 或 OAuth 2.1）
      └── api-gateway :8007（MCP 双栈协议） → blog-service /v1/blog/admin/*（内部密钥）

发布链路
  MCP/管理 API 写库（同事务写 outbox）
    → outbox dispatcher → POST https://blog.beautymoon.cn/api/revalidate
    → Next revalidateTag（精确失效 ISR）
```

请求规则：

- 公开读：`GET/HEAD /api/blog/*` 不需要 cookie/CSRF，路径首段白名单 `posts|tags|series|archive|media|preview|feed.xml`，其余（含 `admin`）404，写方法 405。`preview` 的鉴权在签名 token，`media` 是不可变对象。
- 写：只经 `/api/mcp/blog`（或内网直连 blog-service 管理面）；网关校验账号与有效角色（仅 `admin` 可写）后，带 `X-Internal-Secret` + `X-Account-Id` + `X-Api-Key-Id` 调管理 API。
- 服务间禁止跨库；blog-service 不校验用户 JWT（`BLOG__AUTH_ENABLED=false`），管理面只认内部密钥，留空即 401（fail closed）。

## 4. `services/blog-service`

### 4.1 职责与骨架

```text
services/blog-service/
  blog/
    main.py                 # create_service_app + outbox dispatcher + revalidate consumer
    core/config.py          # Settings(env_prefix="BLOG__")
    core/storage.py         # ArtifactStore 装配（filesystem / COS）
    models/blog.py          # Post / Tag / Series / Topic / PostRevision / Media
    repositories.py         # PostRepository / TagRepository / SeriesRepository / TopicRepository
    services/
      posts.py              # 公开查询：list_published / adjacent / tags / series / archive
      topics.py             # 专题公开查询、章节分组、文章写侧 topic 解析
      editorial.py          # 文章写编排：create/update/publish/unpublish/archive/delete/restore/rollback
      topic_editorial.py    # 专题创建/更新（版本乐观锁）
      revisions.py          # 修订快照与 outbox 事件（editorial 拆分）
      feed.py               # RSS 2.0 渲染
      preview.py            # HMAC 预览 token 签发/校验
      media.py              # 图片校验、对象存储、媒体元数据
      revalidate.py         # outbox 消费者：POST Next /api/revalidate
    api/v1/public.py        # /v1/blog/*
    api/v1/admin.py         # /v1/blog/admin/*
    importer/mdx.py         # MDX ↔ frontmatter 解析/序列化
    importer/topic.py       # 专题目录（topic.yml + 章节 markdown）解析
    cli.py                  # python -m blog_service.cli import|import-topic|export
  migrations/versions/5802a4badbc9_blog_content_tables.py
  migrations/versions/c3f1a9d7b2e4_blog_media.py
  migrations/versions/9d4e2f7a1b3c_blog_topics.py
  tests/
```

- 端口 `8010`，Nx 项目名 `blog-service`，健康检查 `/healthz`；镜像复用 `deploy/docker/python-service.Dockerfile`。
- 依赖：`fastapi`、`uvicorn`、`sqlalchemy`/`asyncpg`、`alembic`、`common`、`database`、`events`、`PyYAML`。
- 配置前缀 `BLOG__`：`DATABASE_URL`、`AUTH_ENABLED=false`、`INTERNAL_SECRET`、`SITE_URL/SITE_TITLE/SITE_DESCRIPTION/SITE_LANGUAGE`、`REVALIDATE_URL/REVALIDATE_SECRET/REVALIDATE_TIMEOUT_SECONDS`、`OUTBOX_ENABLED/OUTBOX_DISPATCH_INTERVAL_SECONDS/OUTBOX_BATCH_SIZE/OUTBOX_MAX_ATTEMPTS`；预览与图片：`PREVIEW_SECRET/PREVIEW_TTL_SECONDS`、`ARTIFACT_STORE/ARTIFACT_ROOT/ARTIFACT_COS_*`、`MEDIA_MAX_BYTES/PUBLIC_MEDIA_BASE_URL`。

### 4.2 数据模型

```text
blog_posts(UUIDMixin, AccountMixin, TimestampMixin)
  slug            varchar(120) unique, 不可改
  title           varchar(80)
  description     varchar(200)
  body_mdx        text
  published_on    date           # frontmatter date
  updated_on      date null
  status          varchar(16)    # draft | published | archived
  version         int            # 乐观锁，每次写 +1
  reading_minutes int
  lang            varchar(16)    # ts | python | mixed
  demo            json null      # {repo,path,commit,language,runtime,run,port,status,live}
  series_id       uuid null → blog_series.id
  series_order    int null
  topic_id        uuid null → blog_topics.id（ON DELETE SET NULL）
  topic_order     int null       # 属于专题时必填
  topic_part      varchar(80) null  # "部/篇"分组
  source_url      varchar(500) null # 章节原文链接（转载/翻译）
  published_at / archived_at / deleted_at   timestamptz null
  account_id      varchar(32)    # 作者/导入来源（导入默认 "import"）

blog_tags(name varchar(24) unique)
blog_series(name varchar(40) unique)
blog_topics(UUIDMixin, AccountMixin, TimestampMixin)
  slug            varchar(120) unique, 不可改
  title           varchar(80)
  subtitle        varchar(160) null
  description     varchar(200)
  intro_mdx       text           # 落地页导读
  cover_key       varchar(200) null  # 复用 blog_media 的 key
  status          varchar(16)    # ongoing | completed | archived
  kind            varchar(16)    # original | translation | reprint
  lang            varchar(16)    # ts | python | mixed
  source          json null      # {title,url,author,license,license_url,repo}
  sort_order      int
  version         int            # 乐观锁（专题没有修订历史）
blog_post_tags(post_id, tag_id) 主键联合
blog_post_revisions(id, post_id, version, snapshot json, actor_account_id, api_key_id, note)
  unique(post_id, version)
blog_media(UUIDMixin, AccountMixin, TimestampMixin)
  key             varchar(200) unique   # media/{uuid4hex}.{png|jpg|gif|webp}
  filename        varchar(255)
  content_type    varchar(120)
  size_bytes      int
  sha256          varchar(64)
  deleted_at      timestamptz null
outbox_events / processed_events  # events 库，事务性 outbox
```

- 关系表与标签在文章写入时按名 ensure（不预置）。
- 状态机：`draft → published → archived`；`unpublish` 回 `draft`；`delete` 落 `deleted_at` 软删（slug 仍占用，`restore` 恢复）；`rollback` 新建版本而非改写历史。
- 图片对象本身在对象存储（filesystem 或 COS），`blog_media` 只存元数据与 key；上传先写对象再落库，库回滚会留孤儿对象（可接受，按 key 可人工清理）。

### 4.3 公共只读 API（`/v1/blog/*`，匿名）

| 方法/路径                          | 说明                                                                                    |
| ---------------------------------- | --------------------------------------------------------------------------------------- |
| `GET /posts`                       | 已发布列表；`tag`/`series`/`topic`/`year`/`lang`/`q`，`limit` 默认 20（≤100）、`offset` |
| `GET /posts/{slug}`                | 文章详情（含 `content`）；草稿/归档/删除 → 404                                          |
| `GET /posts/{slug}/adjacent`       | `{newer, older}`，按 `published_on` 倒序                                                |
| `GET /tags`                        | `[{tag,count}]`（仅已发布文章的标签）                                                   |
| `GET /tags/{tag}/posts`            | 标签下文章                                                                              |
| `GET /series`                      | `[{name,posts,latestDate}]`，系列内按 `series_order`                                    |
| `GET /series/{name}/posts`         | 系列文章                                                                                |
| `GET /topics`                      | 连载中/已完成的专题 + 章节数/最新章节；`archived` 不返回                                |
| `GET /topics/{slug}`               | 专题详情：导读、来源许可、`parts:[{name,posts}]`；归档/不存在 404                       |
| `GET /topics/{slug}/posts`         | 专题章节（已发布，按 `topic_order` 拍平）                                               |
| `GET /archive`                     | `[{year,posts}]`                                                                        |
| `GET /feed.xml`                    | RSS 2.0（标题/链接/摘要/日期）                                                          |
| `GET /preview/posts/{slug}?token=` | 签名预览：可读 draft/archived，软删 404；secret 未配 503                                |
| `GET /media/{key}`                 | 图片字节；ETag=`"sha256"`、immutable 缓存、支持 `If-None-Match`→304                     |

响应字段与旧前端保持一致：`PostMeta{slug, frontmatter{title,description,date,updated,tags,series,seriesOrder,topic,topicTitle,topicOrder,topicPart,sourceUrl,draft,lang,demo}, readingMinutes}`，详情再加 `content`。专题输出 `TopicSummary{slug,title,subtitle,description,status,kind,lang,coverUrl,postCount,latestDate,source}`，详情再加 `intro` 与 `parts`。

### 4.4 管理写 API（`/v1/blog/admin/*`）

双门槛：`X-Internal-Secret` 必须等于 `BLOG__INTERNAL_SECRET`；`X-Account-Id` 必须存在（由网关完成认证与管理员角色鉴权）。`X-Api-Key-Id` 可选，写入修订记录。

| 方法/路径                         | 说明                                               |
| --------------------------------- | -------------------------------------------------- |
| `GET /posts`                      | 管理列表；`status`、`include_deleted`、分页        |
| `GET /posts/{slug}`               | 详情（含草稿/归档/软删）                           |
| `POST /posts`                     | 新建；body 含 `slug/content/status/...`，201       |
| `PATCH /posts/{slug}`             | 局部更新，需 `expected_version`                    |
| `POST /posts/{slug}/publish       | unpublish                                          | archive`  | 状态迁移，body `{expected_version}` |
| `POST /posts/{slug}/delete        | restore`                                           | 软删/恢复 |
| `POST /posts/{slug}/rollback`     | body `{version, expected_version}`，按快照新建版本 |
| `GET /posts/{slug}/revisions`     | 修订列表                                           |
| `POST /posts/{slug}/preview-link` | 签发预览链接：`{slug,token,url,expires_at}`        |
| `POST /media`                     | Base64 上传图片，201 `{key,url,filename,...}`      |
| `GET /topics`                     | 管理列表；`status`、分页（含 archived）            |
| `GET /topics/{slug}`              | 专题详情（含导读与章节分组）                       |
| `POST /topics`                    | 新建专题，201；slug 唯一                           |
| `PATCH /topics/{slug}`            | 局部更新/改 status，需 `expected_version`          |

- 并发冲突统一 409 `blog.version_conflict`，details 带当前 `version`。
- 发布前校验：title/description/date/1–6 个 tag；`series` 与 `series_order` 必须成对。
- 每次成功写入同事务落 outbox 事件 `blog.post`（`record_events=True`），dispatcher 至少一次投递。

### 4.5 ISR 失效链路

1. 写操作提交时 outbox 记 `blog.post`（payload 带 `slug`、动作、受影响 tag）。
2. `OutboxDispatcher` 轮询 → `RevalidateConsumer` POST `BLOG__REVALIDATE_URL`，头 `x-revalidate-secret`，body `{tags:[...]}`；同时处理 `blog.topic.*` 事件（专题元信息变更）。
3. `apps/blog/app/api/revalidate/route.ts` 校验 secret，只接受 `blog-*` 白名单（`blog-posts|blog-taxonomy|blog-series|blog-topics|blog-archive|blog-feed|blog-sitemap|blog-post:<slug>|blog-topic:<slug>`，≤50 个），逐个 `revalidateTag(tag,'max')`。
4. 失败按 outbox 退避重试，超 `OUTBOX_MAX_ATTEMPTS` 落 `failed`；未配置 `REVALIDATE_URL` 时只落库不投递（本地/测试默认）。
5. 文章事件 payload 带 `topic`，因此章节发布/下线会同时失效 `blog-topic:<slug>`；专题本身变更发 `blog.topic.updated.v1`，失效 `blog-topics` 与单个专题 tag。

### 4.6 内容迁移与 CLI

```sh
cd services/blog-service
uv run python -m blog_service.cli import --content-dir ../../apps/blog/content [--dry-run] [--update] [--account-id import]
uv run python -m blog_service.cli import-topic --dir <专题目录> [--dry-run] [--update] [--publish] [--account-id import]
uv run python -m blog_service.cli export --output-dir /tmp/blog-export
```

- 导入是**幂等 upsert**：默认按 slug 跳过已存在；`--update` 覆盖并升版+落修订；`draft: true` 以草稿入库，其余直接发布。
- 导入**不写 outbox**（避免一次触发几十次 ISR 失效）；`--dry-run` 只解析校验。
- 阅读时长沿用前端算法：中文 350 字/分、英文 220 词/分，至少 1 分钟。
- 迁移完成后 `apps/blog/content/` 只读保留一个版本，确认线上稳定后删除；之后内容只存在于 `beauty_blog`。
- 导入只搬文本；正文引用的本地图片需另经 `POST /v1/blog/admin/media`（MCP `upload_image`）上传，再用返回的 `markdown` 替换正文图片（或把原地址换成返回的 `url`）。

### 4.7 草稿预览与图片上传（2026-11-30）

**预览链接**：管理面签发、公开面校验，不引入草稿账号体系。

- token = `{exp}.{hex(HMAC-SHA256(PREVIEW_SECRET, "blog-preview:{slug}:{exp}"))}`，`exp` 为 unix 秒；`PREVIEW_TTL_SECONDS` 默认 86400（60 秒~30 天）。签名绑定 slug，A 文章的 token 读 B 文章 → 403 `blog.preview_token_invalid`，过期同样是 403 且 details 带 `expired:true`。
- `PREVIEW_SECRET` 为空时管理面与公开面都 503 `blog.preview_disabled`（fail closed）。
- `POST /v1/blog/admin/posts/{slug}/preview-link` 返回 `url = {SITE_URL}/posts/{slug}?preview={token}`；生成前用 `require_preview` 确认文章未软删。
- 公开预览接口返回完整 `PostOut`（draft/archived 也可读），软删仍 404；不写 outbox、不影响 feed/sitemap。

**图片上传**：

- `POST /v1/blog/admin/media` 接收 `{filename, content_type, content_base64, alt?}`；`content_type` 归一化小写并忽略参数（`IMAGE/PNG; charset=binary` → `image/png`），文件名去掉路径与危险字符，`alt` 上限 200。
- 允许 `image/png|jpeg|gif|webp`，并校验文件头魔数；Base64 严格解码，`MEDIA_MAX_BYTES`（默认 5MB）超限 413 `blog.media_too_large`。
- key = `media/{uuid4hex}.{ext}`；对象经 `common.artifacts.ArtifactStore` 写 `ARTIFACT_STORE`（**`cos` 默认**，需配齐桶/地域/密钥，缺项启动即失败；本地无凭据可显式切 `filesystem`），元数据落 `blog_media`。
- 响应 `{key,url,filename,content_type,size_bytes,sha256,alt,markdown}`；`markdown` 是转义过方括号/反斜杠的 Markdown 图片片段（alt 文本 + 括号包裹的公开 URL，alt 缺省用文件名），可直接贴进正文。
- 公开读取只接受 `^media/[a-f0-9]{32}\.(png|jpg|gif|webp)$`，查库未软删后返回字节，带 `ETag`、`Cache-Control: public, max-age=31536000, immutable`、`X-Content-Type-Options: nosniff`。
- 网关 MCP 请求体上限相应从 1MB 提到 **8MB**（Base64 膨胀 ≈33%），blog-service 自身仍按 5MB 限制。

### 4.8 专题（2026-12-06）

**定位**：专题是「一本书」，用于成体系记录一门技术（技术栈精读、官方文档转载/翻译、书籍伴读）。与 `series` 的区别：`series` 只是「名字 + series_order」的扁平分组；专题是一等实体，带导读、分篇、封面、来源与许可、生命周期状态。

**数据与关系**：

- `blog_topics` 独立表，slug 建后不可改；`version` 做乐观锁（专题没有修订历史，章节正文的修订仍走 `blog_post_revisions`）。
- 一篇文章最多属于一个专题：`blog_posts.topic_id` + `topic_order`（必填，≥1）+ 可选 `topic_part`、`source_url`。
- `topic` 与 `topicOrder` 必须成对；`topicPart` 依附 `topic`；引用不存在的专题返回 409 `blog.topic_not_found`（不自动建专题）。单独改 `topic_order` 而没有 `topic` 返回 409 `blog.topic_fields_invalid`。
- 章节仍是普通文章：公开列表、标签、归档、RSS、sitemap 都包含；**首页「最新笔记」流排除**带 `topic` 的文章，改由首页「专题」区呈现。

**目录排序与分组**：章节按 `topic_order`、`published_on`、`slug` 升序；`topic_part` 相同的章节归为一组，组之间按组内最小 `topic_order` 排序；未标注 part 的归入无标题分组。不做 `(topic_id, topic_order)` 唯一约束（便于重排）。

**可见性**：`status=archived` 的专题公开列表不返回、详情 404；其章节仍可单独访问，公开 frontmatter 不再输出 `topic/topicTitle/topicOrder/topicPart`（按普通文章展示，`sourceUrl` 保留），管理面仍能看到完整归属。专题不提供硬删，归档即可。

**来源与许可**：专题级 `source{title,url,author,license,license_url,repo}`，章节级 `sourceUrl`；落地页渲染「Source / License」，章节页渲染原文链接。专题封面复用 `blog_media` 的 key，出参拼成 `coverUrl`。

**导入（`import-topic`）**：目录约定如下；默认全部建草稿，`--publish` 才发布（frontmatter `draft: true` 的章节即使加 `--publish` 也保持草稿）。导入不写 outbox，缓存自然过期。

```text
<dir>/
  topic.yml          # slug/title/subtitle/description/kind/lang/status/source/
                     # intro/sort_order/cover_key/date/tags
  intro.mdx          # 可选；优先于 topic.yml 的 intro
  01-path-params.mdx # 章节：title 必填，description/part/order/sourceUrl/tags/date/slug/draft 可选
  advanced/01-xxx.mdx # 可选一层子目录，子目录名作为 topic_part
```

- 章节 slug：frontmatter `slug` > 顶层文件名 stem > 嵌套「子目录-stem」；`order`：frontmatter `order` > 文件名数字前缀 > 文件顺序。
- `description` 缺省从正文首个非标题段落截断 200 字；`tags` 缺省用 `topic.yml.tags`（再缺省 `[专题slug]`）；`date` 缺省用 `topic.yml.date`，再缺省当天。
- 幂等：专题按 slug 创建/复用，章节按 slug 跳过；`--update` 覆盖升版并落修订。
- 批量转载外部文档走这个 CLI；MCP 只适合逐章微调，不适合搬几十章。

## 5. `apps/blog`（SSR/ISR）

### 5.1 数据层

`apps/blog/lib/blog/api.ts`：

- `BLOG_API_BASE` 默认 `http://127.0.0.1:8007/api/blog`（生产配 `https://api.beautymoon.cn/api/blog`）。
- 只允许在 Server Component / Route Handler 使用；显式 `cache:'force-cache'` + `next:{revalidate,tags}`（Next 15+ 默认 no-store，不能省略）。
- `blogGet` 非 2xx 抛 `BlogApiError`；`blogGetOptional` 把 404 当 null（文章不存在）。
- `blogGetPreview(path, token)` 走 `cache:'no-store'`，token 以查询参数拼接；预览页永不进 ISR 缓存。

缓存策略：

| 数据           | revalidate | tags                                                                        |
| -------------- | ---------- | --------------------------------------------------------------------------- |
| 列表/详情      | 60s        | `blog-posts`、`blog-post:<slug>`                                            |
| 专题详情       | 60s        | `blog-topics`、`blog-topic:<slug>`、`blog-posts`                            |
| 标签/系列/归档 | 300s       | `blog-posts`、`blog-taxonomy`、`blog-series`、`blog-topics`、`blog-archive` |
| feed/sitemap   | 3600s      | `blog-feed`、`blog-sitemap`                                                 |

内容页均为 `force-dynamic`（配合 fetch 级缓存与 tag 失效），`/mcp` 与 `not-found` 例外；不再有 `generateStaticParams`/`dynamicParams`。

### 5.2 路由

| 路由                          | 说明                                                                                                      |
| ----------------------------- | --------------------------------------------------------------------------------------------------------- |
| `/`                           | 文章列表 + 专题区（专题章节不进「最新笔记」流）                                                           |
| `/posts/[slug]`               | 详情（MDX 服务端编译）；带 `?preview=<token>` 时走草稿预览；属于专题时左侧显示全书目录与章内上一章/下一章 |
| `/tags/[tag]`                 | 标签聚合                                                                                                  |
| `/series/[name]`              | 系列目录                                                                                                  |
| `/topics`                     | 专题索引                                                                                                  |
| `/topics/[slug]`              | 专题落地页：封面、导读、来源许可、按部分组的章节目录                                                      |
| `/archive`                    | 年月归档                                                                                                  |
| `/feed.xml`                   | Route Handler 转发 blog-service 的 RSS                                                                    |
| `/api/revalidate`             | 发布回调（secret + tag 白名单）                                                                           |
| `/sitemap.xml`、`/robots.txt` | 仍由 `app/sitemap.ts`/`app/robots.ts` 生成                                                                |

- 预览：`app/posts/[slug]/page.tsx` 读 `searchParams.preview`，有 token 时调 `getPostForPreview`、跳过上一篇/下一篇、顶部渲染「预览模式」横幅，metadata 置 `robots: noindex` 且不声明 canonical；token 无效/过期渲染提示页而非 404 页。
- slug 一经发布不可改（服务端唯一约束）；改名需在网关或 Vercel 配 301。
- MDX 渲染仍在 Next：`next-mdx-remote/rsc` + `remark-gfm` + `remark-math` + `rehype-slug` + `rehype-autolink-headings` + `rehype-pretty-code` + `rehype-katex`；KaTeX 的 CSS 由根 layout 引入，公式在服务端渲染成 HTML，运行时不把 KaTeX/Shiki 发到浏览器。TOC 仍由 `lib/blog/toc.ts` 从正文抽取，锚点与旧站一致。`$...$`/`$$...$$` 同时解决了 MDX 把 LaTeX 花括号当 JS 表达式解析的问题（否则含公式的章节会编译失败）。
- 正文图片用原生 `img`（`components/mdx-components.tsx` 的 `ContentImage`）：`max-width:100%`、`height:auto`，带 `loading="lazy"`/`decoding="async"`；Markdown 的 title 渲染成 `figcaption`。图片 URL 已按内容寻址且 immutable，不引入 `next/image`，也不需要 `remotePatterns`。
- `next.config.ts` 移除 `output:'export'`；`images.unoptimized` 保留（不走 Next 图片优化器）；`transpilePackages:['@beauty/design']` 保留。
- 依赖移除 `gray-matter`、`scripts/blog-feed.mjs`；feed 改由 Route Handler 提供。

### 5.3 部署

- Vercel 独立项目，Root Directory `apps/blog`；需要 Node 运行时（SSR/ISR），不能再按纯静态托管。
- 环境变量：`BLOG_API_BASE=https://api.beautymoon.cn/api/blog`、`BLOG_REVALIDATE_SECRET=<与 blog-service 同值>`。
- 版本回滚只回滚 Next 代码；文章内容在数据库，回滚代码不会回滚文章（需要时用修订 `rollback`）。
- 缓存兜底：即使 revalidate 回调失败，页面最多 60/300/3600 秒后自然过期，不会永久陈旧。

## 6. api-gateway 的博客面

### 6.1 公开只读代理

- 路由 `GET/HEAD /api/blog/{path}` → `blog-service /v1/blog/{path}`；`feed.xml` 特判。
- 首段白名单 `posts|tags|series|topics|archive|media|preview|feed.xml`；`admin`、`..`、编码穿越一律 404；`POST/PUT/PATCH/DELETE` → 405。预览 token 与 `If-None-Match` 经查询串/请求头原样透传。
- 不要求 session/CSRF，不放行任何写；独立限流桶 `API_GATEWAY__BLOG_RATE_LIMIT_PER_MINUTE`（默认 600/min/IP）。
- 必须注册在通用 `/api/{path}` 代理**之前**；路由顺序：health → auth → mcp_oauth → connector_oauth → **blog_public** → **mcp_blog** → proxy。
- 配置：`API_GATEWAY__BLOG_BASE_URL`（默认 `http://127.0.0.1:8010`）。

### 6.2 博客 MCP（`/api/mcp/blog`）

- 协议、Streamable HTTP、无状态语义由 `mcp-service` 的官方 MCP SDK 提供；网关只做 `/api/mcp/blog` → `mcp-service /mcp/blog` 透明转发，不再解析 JSON-RPC、不做 MCP 鉴权。公网 URL 与工具名保持不变。
- `mcp-service` 是通用 MCP 接入层：OAuth 资源服务、provider 注册、工具 Schema、scope 裁剪和观测只实现一次；`blog` 是其中一个 provider，通过内部 API 调 `blog-service`，不直接访问博客数据库。
- 认证：`Authorization: Bearer`，API Key（`bm_live_` 前缀）走 account-service `POST /v1/api-keys/verify`，或 OAuth 2.1 introspect；token 绑定当前 provider 的 resource URL，`/.well-known/oauth-protected-resource/api/mcp/blog` 暴露 RFC 9728 元数据。
- 写/管理授权：account-service 在 verify/introspect 响应返回有效角色 `role`；写工具要求 `mcp:tools:call` + `admin`，`list_revisions` 要求 `mcp:tools:read` + `admin`，普通账号只读。角色缺失按 `user`（fail closed）。
- 工具使用 Pydantic 入参/出参，返回 `structuredContent` 并保留文本 JSON 回退；annotations 补齐 `readOnlyHint`/`destructiveHint`/`idempotentHint`/`openWorldHint`；`tools/list` 与 `tools/call` 按 scope 过滤。
- 服务端识别名 `blog`，工具在平台内命名为 `mcp__blog__<tool>`：

| 工具                  | 类型 | 说明                                                               |
| --------------------- | ---- | ------------------------------------------------------------------ |
| `guide`               | 读   | 返回完整操作指引（建议首次使用先读）                               |
| `list_posts`          | 读   | 分页/标签/系列/专题/年份/语言/关键词                               |
| `get_post`            | 读   | 按 slug 取详情（含正文）                                           |
| `list_taxonomy`       | 读   | 标签/系列/归档三合一                                               |
| `list_topics`         | 读   | 连载中/已完成专题 + 章节数/最新章节                                |
| `get_topic`           | 读   | 专题详情：导读、来源许可、按部分组的章节目录                       |
| `create_topic`        | 写   | 新建专题（slug 建后不可改）                                        |
| `update_topic`        | 写   | 局部更新/改 status，必须带 `expected_version`                      |
| `create_post`         | 写   | 新建草稿或直接发布（可带 topic/topic_order/topic_part/source_url） |
| `update_post`         | 写   | 局部更新，必须带 `expected_version`                                |
| `publish_post`        | 写   | 发布                                                               |
| `unpublish_post`      | 写   | 下线回草稿                                                         |
| `archive_post`        | 写   | 归档                                                               |
| `delete_post`         | 破坏 | 软删；必须传 `confirm_slug` 且与 slug 完全一致                     |
| `restore_post`        | 写   | 恢复软删                                                           |
| `list_revisions`      | 管理 | 修订列表（含草稿快照，仅 admin）                                   |
| `rollback_post`       | 写   | 按历史版本回滚（生成新版本）                                       |
| `create_preview_link` | 写   | 签发草稿预览链接（返回 url/token/expires_at）                      |
| `upload_image`        | 写   | Base64 上传 png/jpeg/gif/webp，返回 url 与正文 Markdown            |

- 工具 annotations 按读写分级；`delete_post` 标 destructive，平台侧仍会走人工确认。
- `mcp-service` 用 `MCP_SERVICE__BLOG_INTERNAL_SECRET` 调 blog-service 管理面；该密钥与 `BLOG__INTERNAL_SECRET` 必须同值，各环境独立。

### 6.3 agent-orchestrator 接入

- 不新增 MCP 预设：博客 MCP 支持标准远程 HTTP 接入，URL 用公网 `https://api.beautymoon.cn/api/mcp/blog`；OAuth 2.1 与 API Key 均可，OAuth 客户端可通过 protected resource metadata 发现 account-service。
- 若坚持走内网地址 `http://api-gateway:8007/api/mcp/blog`，需把 **host** `api-gateway`（不是整条 URL）加进 `AGENT_ORCHESTRATOR__MCP_ALLOWED_HOSTS`，否则出站 SSRF 校验会拒绝私网目标。
- 工具缓存刷新后以 `mcp__blog__*` 出现在工具目录；写工具按 annotations 触发人工确认。
- 站点侧：`apps/blog` 的 `/mcp` 是静态预渲染的操作指引页（端点、客户端配置、工具面与写作流程），导航、页脚、首页与 sitemap 均已挂入口；工具面变化时需同步该页与 `guide` 工具文本。

## 7. 测试与门禁

- `services/blog-service`：`cd services/blog-service && uv run pytest tests/ -q`，aiosqlite + MockTransport，零网络；覆盖率门槛 85。重点覆盖：公共查询过滤、状态迁移、版本冲突 409、修订/回滚、feed、revalidate 消费者、导入幂等；预览（签名/过期/绑定 slug/禁用 fail closed/软删 404）与图片（1x1 PNG 往返、ETag/304、魔数、大小 413、无 store 503、返回 Markdown/alt 转义）；专题（CRUD/版本冲突/公开排序与分组/归档可见性/封面 URL/来源许可往返）与 `import-topic`（目录解析、默认草稿、`--publish`、幂等、`--update`）。当前 88 passed，覆盖率约 89.6%。
- `services/api-gateway`：`uv run pytest tests/ -q`；重点覆盖：白名单/穿越 404、写方法 405、独立限流、MCP 双栈与版本头、鉴权失败、管理员角色 fail closed、专题工具的 admin 门与文章 topic 字段透传。
- `apps/blog`：`npx nx test @beauty/blog -- --run`（posts 聚合测试改为对 API 客户端打桩）、`npx nx typecheck @beauty/blog`、`npx nx build @beauty/blog`。
- 门禁：`node scripts/check-doc-drift.cjs`（10 服务端口/23 版本字段）、`bash scripts/check-docs.sh`、`docker compose -f deploy/docker-compose.yml config -q`、CI 的 `python-lint/python-test×14` 与 `alembic-check×8`。
- 迁移检查：改表必须配 alembic 迁移；服务目录内 `uv run alembic check`。

## 8. `labs/` 实验区

### 8.1 定位与单向依赖

`labs/` 是主仓内的实验与学习区（实验孵化与学习留档并重），不再是本地一次性草稿：

- **源码入库**：`.gitignore` 不再忽略 `labs/`，只继续忽略 `labs/*/artifacts/` 等产物；
- **依赖独立**：每个 lab 自带依赖清单与锁文件（TS 为 `package-lock.json`，Python 为 `uv.lock`），在 lab 目录独立安装与运行；不登记根 npm/uv workspace、根 `tsconfig.json` 与 Nx 项目图，根锁文件不包含 labs；
- **单向依赖**：labs 项目可显式引用主仓包（TS `file:` 依赖、Python `path` 依赖），传递依赖解析进 lab 自己的锁文件；主仓 `apps/`、`packages/`、`services/`、`tools/`、`evals/` 不得引用 labs 的包、路径或模块，根 `workspaces` / `pyproject.toml` / `tsconfig.json` / 锁文件不得登记 labs；
- **目录约定**：`labs/<slug>/`，不按语言拆分；TS 包名 `@beauty/lab-<slug>`，Python 分发名 `lab-<slug>`、模块名 `lab_<slug>`；
- **学习产出**：每个 lab 必须有 `README.md`（状态行 + 目标/运行/结论/遗留），并在 `labs/README.md` 索引登记；
- **不发布**：`nx.json` 的 `release.projects` 排除 `!@beauty/lab-*` 与 `!lab-*`；labs 不部署、不写生产迁移。

新建 TS / Python labs 项目的步骤、README 模板与完整生命周期见 `labs/README.md`。

### 8.2 接入与门禁

1. TS lab 的 `package.json` 必须 `private: true`、命名为 `@beauty/lab-<slug>`，自带 `package-lock.json` 与独立 `tsconfig.json`（不 `extends` 根 `tsconfig.base.json`），不声明 `nx.tags`；根 `package.json` 的 `workspaces` 与根 `tsconfig.json` 不登记 labs；
2. Python lab 自带 `pyproject.toml` 与 `uv.lock`，在 lab 目录执行 `uv sync` 生成独立 `.venv`；根 `pyproject.toml` 的 `[project].dependencies`、`[tool.uv.workspace].members`、`[tool.uv.sources]` 不登记 labs；
3. 主仓 CI 不跑 lab 测试，只保留 `docs-check` 中的 `scripts/checks/workspace.mjs` 卫生门禁；`format-check` 的 Prettier / ruff format 仍覆盖全仓文本格式；主仓 `npm ci`、`uv sync`、`nx affected` 不安装或调度 labs；
4. `scripts/checks/workspace.mjs` 校验：labs README 存在、每个 lab 有 README 且声明状态行、在 `labs/README.md` 索引登记、源码未被忽略、artifacts 仍忽略、每个 lab 自带锁文件且锁文件入库、根 `workspaces` / `tsconfig.json` / `pyproject.toml` / 锁文件不含 labs、主仓源码与依赖清单无 labs 引用、Nx 项目图不含 labs 项目、release 排除 labs。

### 8.3 生命周期

- **创建**：在 `labs/README.md` 索引登记，按 `labs/README.md` 新建 `labs/<slug>/` 与项目 README（状态 `active`），在 lab 目录安装并生成自己的锁文件；根 workspace / `tsconfig.json` / `pyproject.toml` / 锁文件不做登记；
- **实验/学习**：正常迭代与 PR，结论持续补进 README；阶段性停手标 `paused`；
- **复盘与记录**：文章 frontmatter 的 `demo.path` 写 `labs/<slug>`、运行命令、端口、`status`；截图复制到 `apps/blog/public/blog/<slug>/`（`labs/*/artifacts/` 不提交）；
- **转正（graduated）**：迁入 `apps/`、`packages/` 或 `services/`，把 lab 对主仓包的显式依赖提升为目标项目自己的依赖，删除 labs 目录（含 lab 自己的锁文件），索引留记录，文章 `demo.path` 更新；
- **归档（archived）**：学习完成但不转正的项目保留源码、结论与自己的锁文件，README 状态改 `archived`、文章 `demo.status` 改 `archived`，不再承诺跟进主仓升级；建议把主仓 `file:` / `path` 依赖换成 tarball / wheel 快照；
- **清理（removed）**：误建/重复/无价值或归档后长期损坏的项目，删除 `labs/<slug>/`（含 lab 自己的锁文件），索引与文章引用一并更新；根配置与根锁文件没有登记需要清理。

## 9. 评论（后置，未排期）

- 本期**不写任何评论代码**：不建 comment-service、不改网关评论面、不动 account-service。
- 未来硬约束（D4）：**必须登录才能评论，不做匿名**；公开读。
- 未来形态（摘要）：`services/comment-service`（:8011，`COMMENT__` 前缀，库 `beauty_comment`），公开读、登录写；鉴权复用 account-service 的 OAuth 2.1（授权码 + PKCE），comment-service 做 BFF；届时评估新增 `blog:comments:write` scope、`introspect` 返回展示名、`beauty-blog` 客户端。
- 数据：`comments`、`comment_sessions`、`oauth_flows`、`comment_reports`；审核状态机 `visible/pending/hidden/spam/deleted`、限流、举报、HTML 白名单清洗。
- 部署：blog 站加 `/api` rewrite → 网关 → comment-service；Vercel + 1 容器 + 1 库。
- 启动前检查：确认 D3/D4/D6 仍成立；评估 Cookie 域/CORS/CSRF；确认审核人与隐私声明（存 account_id + 展示名快照，不存邮箱）。

## 10. 运维与回滚

- **发布失败**：MCP 返回 409 表示版本冲突——重新 `get_post` 取当前版本再改；5xx 看 api-gateway 与 blog-service 日志的 `request_id`。
- **页面不更新**：确认 blog-service 的 `REVALIDATE_URL` 指向 `https://blog.beautymoon.cn/api/revalidate`、两侧 secret 相同；否则等自然过期（≤60s）。
- **文章写坏**：`GET /posts/{slug}/revisions` 找版本 → `rollback_post`，或 `delete_post` 下线；修订历史不删。
- **MCP 403/401**：确认 API Key 有 `mcp:tools:call`、账号有效角色为 admin（管理面改 `users.role` 或 `ADMIN_EMAILS`）、网关与 blog-service 的 internal secret 一致。
- **预览链接打不开**：先看 `BLOG__PREVIEW_SECRET` 是否为空（空则 503）、链接是否超过 `PREVIEW_TTL_SECONDS`（403 `expired:true`）、token 是否属于该 slug（403）；重新签发即可。预览链接等同临时凭证，不要贴到公开渠道。
- **图片 404/503**：404 多为 key 已被软删或写入了非 `media/` 前缀；503 是存储后端运行期不可用（COS 网络/权限）。默认 COS 缺配置会在启动期直接失败，而不是 503；本地用 `filesystem` 回退时容器重建丢卷也会 404。上传成功但库回滚会留孤儿对象，可按 key 清理。
- **上传 413**：`MEDIA_MAX_BYTES` 是解码后字节数，MCP 侧 8MB 是 Base64 编码后长度；两边要留出 ≈33% 余量。
- **回滚代码**：api-gateway/blog-service 回滚镜像 tag；apps/blog 回滚 Vercel deployment。数据库迁移只前进（必要时补 down 迁移并演练）。
- **备份**：`beauty_blog` 随 Postgres 常规备份；`blog_service.cli export` 可随时导出 MDX 到对象存储做内容级快照。

## 11. 分期与验收

| 期  | 内容                                                                                 | 状态 |
| --- | ------------------------------------------------------------------------------------ | ---- |
| P1  | blog-service：骨架/模型/迁移/公共读 API/管理写 API/outbox/feed/导入 CLI              | ✅   |
| P2  | api-gateway 公开只读代理 + 独立限流                                                  | ✅   |
| P3  | apps/blog 改 SSR/ISR：API 客户端、页面 async、feed/revalidate 路由                   | ✅   |
| P4  | api-gateway 博客 MCP：15 工具、双栈协议、管理员角色鉴权                              | ✅   |
| P5  | 仓库登记（compose/CI/脚本/文档）、41 篇导入、端到端验收                              | ✅   |
| P6  | 草稿预览（HMAC 链接）与图片上传（对象存储 + `blog_media` + 2 个 MCP 工具）           | ✅   |
| P7  | 专题：`blog_topics`/文章 topic 字段、落地页与章节侧栏、`import-topic`、4 个 MCP 工具 | ✅   |

验收标准：

- `curl https://api.beautymoon.cn/api/blog/posts` 返回已发布文章；`/api/blog/admin/*` 404；`POST /api/blog/posts` 405。
- MCP `tools/list` 返回 19 个 `mcp__blog__*`（含操作指引 `guide` 与 4 个专题工具）；读工具匿名 key 可用，写/管理工具在非 admin 账号下 403。
- 发布一篇新文章后 60 秒内详情/列表可见，且无需部署。
- `nx build @beauty/blog` 通过；博客站首屏来自 SSR（HTML 含文章正文）。
- 导入后文章数、标签数、系列数与 `content/*.mdx` 一致。

导入已在临时 SQLite 上验证：41 篇解析通过、全部入库、导出 41 篇。生产环境对 `beauty_blog` 执行同一命令即可（`BLOG__DATABASE_URL` 指向 Postgres）：

```sh
cd services/blog-service
uv run alembic upgrade head
uv run python -m blog_service.cli import --content-dir ../../apps/blog/content
```
