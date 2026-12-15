"""博客 MCP 工具声明:名称前缀、入参 schema 与 tools/list 目录。

与执行器(blog_mcp/)拆开,避免单文件越过体量 ratchet 的 500 行口径;
写权限(scope/admin)判定仍在 blog_mcp.tools.call_tool。
"""

from __future__ import annotations

from typing import Any

#: 工具名统一前缀,平台侧展示为 mcp__blog__<tool>
TOOL_PREFIX = "mcp__blog__"
#: slug 的唯一合法形态:小写字母/数字/连字符,且以字母或数字开头
SLUG_PATTERN = r"^[a-z0-9][a-z0-9-]*$"

_SLUG_SCHEMA = {
    "type": "string",
    "pattern": SLUG_PATTERN,
    "description": "文章 slug(小写字母、数字、连字符)",
}
_VERSION_SCHEMA = {
    "type": "integer",
    "minimum": 1,
    "description": "乐观锁版本号,取自上一次读/写结果",
}
_FRONTMATTER_PROPERTIES: dict[str, Any] = {
    "title": {"type": "string", "maxLength": 80},
    "description": {"type": "string", "maxLength": 200},
    "date": {"type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$"},
    "updated": {"type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$"},
    "tags": {
        "type": "array",
        "items": {"type": "string", "maxLength": 24},
        "minItems": 1,
        "maxItems": 6,
    },
    "series": {"type": "string", "maxLength": 40},
    "series_order": {"type": "integer", "minimum": 1},
    "topic": {
        "type": "string",
        "pattern": SLUG_PATTERN,
        "description": "所属专题 slug(必须已存在)",
    },
    "topic_order": {"type": "integer", "minimum": 1, "description": "专题内章节顺序"},
    "topic_part": {
        "type": "string",
        "maxLength": 80,
        "description": "可选的分部/篇名,用于目录分组",
    },
    "source_url": {
        "type": "string",
        "maxLength": 500,
        "description": "章节原文链接(转载/翻译)",
    },
    "visibility": {
        "type": "string",
        "enum": ["public", "private"],
        "description": "public 所有访客可见;private 仅登录用户可见",
    },
    "lang": {"type": "string", "enum": ["ts", "python", "mixed"]},
    "demo": {"type": "object"},
}

_TOPIC_SLUG_SCHEMA = {
    "type": "string",
    "pattern": SLUG_PATTERN,
    "description": "专题 slug(小写字母、数字、连字符)",
}
_TOPIC_SOURCE_SCHEMA = {
    "type": "object",
    "description": "转载/翻译来源与许可",
    "properties": {
        "title": {"type": "string", "maxLength": 200},
        "url": {"type": "string", "maxLength": 500},
        "author": {"type": "string", "maxLength": 200},
        "license": {"type": "string", "maxLength": 80},
        "license_url": {"type": "string", "maxLength": 500},
        "repo": {"type": "string", "maxLength": 500},
    },
    "additionalProperties": False,
}
_TOPIC_PROPERTIES: dict[str, Any] = {
    "title": {"type": "string", "maxLength": 80},
    "subtitle": {"type": "string", "maxLength": 160},
    "description": {"type": "string", "maxLength": 200},
    "intro": {"type": "string", "description": "专题导读(MDX)"},
    "cover_key": {
        "type": "string",
        "maxLength": 200,
        "description": "封面图片 key(upload_image 返回的 key)",
    },
    "status": {"type": "string", "enum": ["ongoing", "completed", "archived"]},
    "kind": {"type": "string", "enum": ["original", "translation", "reprint"]},
    "lang": {"type": "string", "enum": ["ts", "python", "mixed"]},
    "source": _TOPIC_SOURCE_SCHEMA,
    "sort_order": {"type": "integer"},
    "visibility": {
        "type": "string",
        "enum": ["public", "private"],
        "description": "public 所有访客可见;private 仅登录用户可见",
    },
}


def _tool(
    name: str,
    description: str,
    properties: dict[str, Any],
    required: tuple[str, ...] = (),
    *,
    read_only: bool = False,
    destructive: bool = False,
    idempotent: bool = False,
) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = list(required)
    return {
        "name": TOOL_PREFIX + name,
        "description": description,
        "inputSchema": schema,
        "annotations": {
            "readOnlyHint": read_only,
            "destructiveHint": destructive,
            "idempotentHint": idempotent,
            "openWorldHint": False,
        },
    }


def tool_catalog() -> list[dict[str, Any]]:
    """19 个工具的 MCP 目录(全部列出,写权限在调用时判定)。"""
    return [
        _tool(
            "guide",
            "获取博客 MCP 操作指引(权限、读写流程、版本与错误处理、图片与预览);"
            "首次使用先读",
            {},
            read_only=True,
            idempotent=True,
        ),
        _tool(
            "list_posts",
            "列出已发布文章(按标签/系列/年份/关键词过滤,limit≤100 分页);只读",
            {
                "tag": {"type": "string"},
                "series": {"type": "string"},
                "topic": {
                    "type": "string",
                    "pattern": SLUG_PATTERN,
                    "description": "按专题 slug 过滤",
                },
                "year": {"type": "integer", "minimum": 1},
                "q": {"type": "string", "description": "标题/描述/正文关键词"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                "offset": {"type": "integer", "minimum": 0},
            },
            read_only=True,
            idempotent=True,
        ),
        _tool(
            "get_post",
            "读取一篇已发布文章的正文与元数据;"
            "不含 version,写前用 list_revisions 取版本",
            {"slug": _SLUG_SCHEMA},
            ("slug",),
            read_only=True,
            idempotent=True,
        ),
        _tool(
            "list_taxonomy",
            "读取标签、系列与归档聚合(含系列内文章与年份分组),适合先摸清过滤条件",
            {},
            read_only=True,
            idempotent=True,
        ),
        _tool(
            "list_topics",
            "列出连载中/已完成的专题(含章节数与最新章节);只读",
            {},
            read_only=True,
            idempotent=True,
        ),
        _tool(
            "get_topic",
            "读取专题详情:导读、来源许可与按部分组的章节目录;只读",
            {"slug": _TOPIC_SLUG_SCHEMA},
            ("slug",),
            read_only=True,
            idempotent=True,
        ),
        _tool(
            "create_topic",
            "新建专题(章节的容器);slug 建后不可改,响应 version 供后续写操作",
            {"slug": _TOPIC_SLUG_SCHEMA, **_TOPIC_PROPERTIES},
            ("slug", "title", "description"),
        ),
        _tool(
            "update_topic",
            "局部更新专题;必须带 expected_version(冲突 409),status=archived 即隐藏",
            {
                "slug": _TOPIC_SLUG_SCHEMA,
                "expected_version": _VERSION_SCHEMA,
                **_TOPIC_PROPERTIES,
            },
            ("slug", "expected_version"),
        ),
        _tool(
            "create_post",
            "新建文章;status=draft 为草稿、published 直接发布;"
            "响应 version 供后续写操作",
            {
                "slug": _SLUG_SCHEMA,
                "content": {"type": "string", "description": "MDX 正文"},
                "status": {"type": "string", "enum": ["draft", "published"]},
                **_FRONTMATTER_PROPERTIES,
            },
            ("slug", "title", "description", "date", "tags", "content"),
        ),
        _tool(
            "update_post",
            "局部更新文章;必须带 expected_version(冲突 409);字段无变化不升版",
            {
                "slug": _SLUG_SCHEMA,
                "expected_version": _VERSION_SCHEMA,
                "content": {"type": "string"},
                **_FRONTMATTER_PROPERTIES,
            },
            ("slug", "expected_version"),
        ),
        _tool(
            "publish_post",
            "发布草稿或重新发布已下线/归档文章;需 title/description/content/tags,幂等",
            {"slug": _SLUG_SCHEMA, "expected_version": _VERSION_SCHEMA},
            ("slug", "expected_version"),
            idempotent=True,
        ),
        _tool(
            "unpublish_post",
            "下线文章(回到草稿态,公开面立即不可见);幂等",
            {"slug": _SLUG_SCHEMA, "expected_version": _VERSION_SCHEMA},
            ("slug", "expected_version"),
            idempotent=True,
        ),
        _tool(
            "archive_post",
            "归档文章(不再对外展示,但保留内容);幂等",
            {"slug": _SLUG_SCHEMA, "expected_version": _VERSION_SCHEMA},
            ("slug", "expected_version"),
            idempotent=True,
        ),
        _tool(
            "delete_post",
            "软删文章;必须传 confirm_slug 且与 slug 一致,可用 restore_post 恢复",
            {
                "slug": _SLUG_SCHEMA,
                "expected_version": _VERSION_SCHEMA,
                "confirm_slug": {"type": "string"},
            },
            ("slug", "expected_version", "confirm_slug"),
            destructive=True,
        ),
        _tool(
            "restore_post",
            "恢复一篇软删的文章;文章未被删除时返回 409",
            {"slug": _SLUG_SCHEMA, "expected_version": _VERSION_SCHEMA},
            ("slug", "expected_version"),
        ),
        _tool(
            "list_revisions",
            "列出修订历史(含版本快照,仅管理员);第一条即最新,version 用作乐观锁",
            {"slug": _SLUG_SCHEMA},
            ("slug",),
            read_only=True,
            idempotent=True,
        ),
        _tool(
            "rollback_post",
            "把内容回滚到指定修订(保留当前发布状态);revision_id 来自 list_revisions",
            {
                "slug": _SLUG_SCHEMA,
                "expected_version": _VERSION_SCHEMA,
                "revision_id": {"type": "string"},
            },
            ("slug", "expected_version", "revision_id"),
        ),
        _tool(
            "create_preview_link",
            "为文章(含草稿/归档)签发限时预览链接(默认 24h),返回 url/token/expires_at",
            {"slug": _SLUG_SCHEMA},
            ("slug",),
            idempotent=False,
        ),
        _tool(
            "upload_image",
            "上传 PNG/JPEG/GIF/WebP 图片(Base64,解码后≤5MB),返回 url 与正文 markdown",
            {
                "filename": {"type": "string", "maxLength": 255},
                "content_type": {
                    "type": "string",
                    "enum": ["image/png", "image/jpeg", "image/gif", "image/webp"],
                },
                "content_base64": {
                    "type": "string",
                    "description": "图片的 Base64 编码(单张上限 5MB)",
                },
                "alt": {
                    "type": "string",
                    "maxLength": 200,
                    "description": "图片说明(无障碍 alt 文本),缺省用文件名",
                },
                "visibility": {
                    "type": "string",
                    "enum": ["public", "private"],
                    "description": "private 图片经登录后的博客同源媒体代理读取",
                },
            },
            ("content_type", "content_base64"),
        ),
    ]
