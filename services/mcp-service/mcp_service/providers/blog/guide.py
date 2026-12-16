"""博客 MCP 操作指引。"""

BLOG_MCP_GUIDE = """\
# 博客 MCP 操作指引

## 权限

- 读工具需要 `mcp:tools:read`，写工具需要 `mcp:tools:call` 且账号角色为 `admin`。
- 公开读只返回已发布且公开（visibility=public）的内容；草稿、归档、软删文章
  只能从写接口响应或 `list_revisions` 观察。

## 典型流程

1. 只读查找：`list_taxonomy` → `list_posts` → `get_post`。
2. 新建并发布：`upload_image`（可选）→ `create_post`（记下 version）→
   `publish_post(expected_version=version)`。
3. 修改文章：从上次写响应或 `list_revisions` 取当前 version，再调用
   `update_post`；遇到 409 版本冲突时重新读取版本后重试。
4. 状态流转：`publish_post` / `unpublish_post` / `archive_post` 幂等；
   `delete_post` 是软删，必须传 `confirm_slug`；`restore_post` 恢复。
5. 专题：先 `create_topic` 建容器，再在 `create_post` 中传 `topic` +
   `topic_order` 归属章节；`topic` 必须已存在。

## 版本与错误

- 除 `create_post` 外，写工具都要带 `expected_version`。
- 每次真实写入 version+1，并生成修订快照；字段无变化不升版。
- 版本冲突返回 409，错误详情带 `current_version`。
- 业务失败是工具级结果（isError=true），修正参数后可重试；写超时/5xx 可能
  已生效，重试前先读一次确认。

## 图片

- `upload_image` 支持 png/jpeg/gif/webp，Base64 解码后 ≤5MB，返回 url 与
  Markdown；`visibility=private` 的图片仅登录后经博客媒体代理读取。
"""
