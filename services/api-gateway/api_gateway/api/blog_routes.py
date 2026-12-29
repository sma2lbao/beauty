"""博客代理专用的 route 模板归一化(低基数指标标签)。

通用 `normalize_path_template` 只替换 UUID/hex/数字段,博客的 slug、标签名、
系列名、专题名与 media key 会被原样保留,导致 route 标签基数随内容增长。
这里按 blog-service 的实际路由形状把动态段统一替换成模板占位符;
任何不匹配的合法路径都落到固定 `_unmatched`,绝不回退成原始 path。
"""

from __future__ import annotations

_PUBLIC_PREFIX = "/api/blog"
_PRIVATE_PREFIX = "/api/blog/private"


def _split(path: str) -> list[str] | None:
    stripped = path.strip("/")
    if not stripped:
        return None
    parts = stripped.split("/")
    if any(not part or part in {".", ".."} or "\\" in part for part in parts):
        return None
    return parts


def blog_route_template(path: str, *, private: bool = False) -> str:
    """把博客代理路径归一化为固定路由模板。"""
    prefix = _PRIVATE_PREFIX if private else _PUBLIC_PREFIX
    unmatched = f"{prefix}/_unmatched"
    parts = _split(path)
    if parts is None:
        return unmatched
    root, rest = parts[0], parts[1:]

    if root == "feed.xml" and not rest:
        return f"{prefix}/feed.xml"
    if root == "media" and rest:
        return f"{prefix}/media/{{key}}"
    if root == "posts":
        if not rest:
            return f"{prefix}/posts"
        if len(rest) == 1:
            return f"{prefix}/posts/{{slug}}"
        if len(rest) == 2 and rest[1] == "adjacent":
            return f"{prefix}/posts/{{slug}}/adjacent"
        return unmatched
    if root == "tags":
        if not rest:
            return f"{prefix}/tags"
        if len(rest) == 2 and rest[1] == "posts":
            return f"{prefix}/tags/{{tag}}/posts"
        return unmatched
    if root == "series":
        if not rest:
            return f"{prefix}/series"
        if len(rest) == 2 and rest[1] == "posts":
            return f"{prefix}/series/{{name}}/posts"
        return unmatched
    if root == "topics":
        if not rest:
            return f"{prefix}/topics"
        if len(rest) == 1:
            return f"{prefix}/topics/{{slug}}"
        if len(rest) == 2 and rest[1] == "posts":
            return f"{prefix}/topics/{{slug}}/posts"
        return unmatched
    if root == "archive" and not rest:
        return f"{prefix}/archive"
    if not private and root == "preview" and len(rest) == 2 and rest[0] == "posts":
        return f"{prefix}/preview/posts/{{slug}}"
    return unmatched
