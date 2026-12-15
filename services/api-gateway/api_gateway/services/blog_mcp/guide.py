"""博客 MCP 操作指引:工具 guide 与维护者共用的单一事实来源。"""

BLOG_MCP_GUIDE = """\
# 博客 MCP 操作指引

## 1. 能力与权限

- 认证:`Authorization: Bearer <API Key 或 OAuth token>`;scope 需要
  `mcp:tools:read`(列工具)与 `mcp:tools:call`(调工具),
  读文章资源另需 `artifacts:read`。
- 读工具:任意有效凭证可用,只返回**已发布且公开(visibility=public)**的内容;
  私有内容仅通过博客登录态在博客站内读取。
- 管理面:全部写工具与 `list_revisions` 要求账号有效角色为 `admin`;
  非管理员调用返回 JSON-RPC error(-32000,仅管理员账号可以写/管理博客)。
- 草稿、归档、软删文章在公开读里不可见,当前状态只能从写接口响应或
  `list_revisions` 观察。

## 2. 典型流程

### 2.1 只读查找

1. list_taxonomy:先看现有标签、系列与年份;
2. list_posts:按 tag/series/year/q 过滤,用 limit(≤100) + offset 翻页;
3. get_post:按 slug 取正文与元数据(frontmatter.draft 区分草稿/发布)。

### 2.2 新建并发布

1. (可选)upload_image:先传图,把返回的 markdown 贴进正文;
2. create_post:必填 slug/title/description/date/tags/content,status 缺省
   draft;响应里的 version 就是当前版本,记下来;
3. (可选)create_preview_link:给他人看草稿,返回带 token 的 url(默认 24h);
4. publish_post:expected_version 用 create_post 响应里的 version
   (预览链接不改变版本)。

### 2.3 修改已有文章

1. 取当前版本:上一次写响应里的 version,或 list_revisions
   (按 version 降序,第一条即当前版本);
2. update_post:只传要改的字段 + expected_version;
3. 返回 isError 且文本含“版本冲突”:按第 1 步重新取版本后重试,不要盲目重试。

### 2.4 状态流转

- draft --publish--> published --unpublish--> draft;
- published/draft --archive--> archived,publish_post 可从归档重新发布;
- delete_post 是软删(确认要删时再用),restore_post 恢复;
- 已处于目标状态时,重复 publish/unpublish/archive 是 no-op(版本不变)。

### 2.5 专题与章节

- 专题是「一本书」:create_topic 先建容器(slug/title/description 必填),
  update_topic 改元信息或 status=archived 下线;list_topics/get_topic 只读公开专题。
- 章节仍是普通文章:create_post 时额外传 topic(专题 slug)+ topic_order(≥1),
  可选 topic_part(分部/篇)与 source_url(原文链接);topic 必须已存在,不会自动创建。
- 批量导入外部文档用 blog-service 的 import-topic CLI(topic.yml + 章节 markdown),
  默认建草稿、--publish 才发布;不要用 MCP 逐篇搬运几十章文档。
- 转载/翻译类专题在 source 里记 title/url/author/license/license_url/repo,
  章节用 source_url 记原文;这是版权声明的唯一事实来源。
- 专题章节会出现在公开列表/标签/归档/RSS,但博客首页「最新笔记」流会排除它们。
- 文章与专题支持 visibility=public|private:public 面向访客,private 仅登录用户可见;
  私有专题会连同章节一起从公开面隐藏,公开专题中的私有章节也会被过滤。

## 3. 参数与校验

- slug:^[a-z0-9][a-z0-9-]*$,全局唯一(含已软删),重复创建报 slug 冲突;
- title ≤ 80,description ≤ 200,date/updated 为 YYYY-MM-DD;
- tags 1-6 个,每个 1-24 字符且不能含斜杠;
- series ≤ 40 且必须与 seriesOrder(≥1)同时出现;
- topic 是专题 slug 且必须已存在,topic 与 topicOrder(≥1)成对;
  topicPart ≤ 80 且不能含斜杠,sourceUrl 必须 http(s);
- 专题:title ≤ 80、description ≤ 200、subtitle ≤ 160;status ∈
  ongoing/completed/archived,kind ∈ original/translation/reprint;
- lang ∈ ts/python/mixed;content 为 MDX;
- 发布门槛:title/description/content/tags 均非空,属系列/专题必须有对应 order,
  否则返回“文章还不能发布”。

## 4. 版本与并发

- 除 create_post 外,所有写工具都必须带 expected_version;
- 每次真实写入让 version+1,并落一条修订快照;
- 版本冲突返回 409(blog.version_conflict),详情带 current_version;
- 字段无变化的 update_post 不升版、不落修订(幂等);
- rollback_post 需要 revision_id(来自 list_revisions),只回滚正文与
  frontmatter,保留当前发布状态;回滚本身也是一次写入,会升版。

## 5. 错误处理

- 业务失败是工具级结果:isError=true + 中文说明,修正参数后可重试;
- 权限/scope 失败是 JSON-RPC error(-32000),改权限而不是改参数;
- 常见错误:文章/专题不存在(404)、slug 冲突、版本冲突(409)、发布门槛、
  “文章未被删除,无需恢复”(409)、专题字段不完整、预览未配置(503)、
  图片超限(413);
- 写工具超时/5xx 时可能“已生效但没拿到响应”:重试前先读一次确认;
  create_post 不幂等(重复创建会冲突);
- 返回里的对象存储 URL 保持原样,不要改写。

## 6. 图片与预览

- upload_image:content_type ∈ png/jpeg/gif/webp,content_base64 是原始
  字节的 Base64(解码后 ≤5MB),返回 url 与可直接贴进正文的 markdown;
  visibility=private 的图片只能经博客登录后的 /api/media/* 读取;
- 正文图片限宽等比缩放;Markdown 紧随其后的“图注”会成为图注;
- 预览 token 绑定 slug 且默认 24h 过期,过期后重新调用
  create_preview_link。

## 7. 返回值

- 读工具返回博客公开 API 的 JSON(posts/post/taxonomy);
- 写工具返回管理面 JSON:slug/frontmatter/readingMinutes/content/version/
  status/deleted;
- resources/list + resources/read(blog://posts/<slug>)可读已发布正文,
  需要 artifacts:read scope。
"""
