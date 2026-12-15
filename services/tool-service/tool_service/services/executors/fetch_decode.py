"""fetch 的文本判定与解码:content-type 白名单、charset 解码与错误体提示。"""

from __future__ import annotations

import re

#: 视为文本的 content-type(前缀匹配);其余按二进制拒绝。
TEXT_CONTENT_TYPES = (
    "text/",
    "application/json",
    "application/ld+json",
    "application/xml",
    "application/xhtml+xml",
    "application/rss+xml",
    "application/atom+xml",
    "application/yaml",
    "application/x-yaml",
    "application/toml",
)
#: content-type 里的 charset 参数。
_CHARSET_RE = re.compile(r"charset=([A-Za-z0-9_.:-]+)", re.IGNORECASE)
#: 错误响应体截断长度(只进 hint)。
ERROR_BODY_CHARS = 300


def charset(content_type: str) -> str | None:
    """从 content-type 里取 charset(小写);没有则 None。"""

    match = _CHARSET_RE.search(content_type)
    return match.group(1).lower() if match else None


def is_text(content_type: str) -> bool:
    """content-type 是否属于可当文本返回的类型;空值按文本处理。"""

    normalized = content_type.strip().lower()
    if not normalized:
        return True
    return any(
        normalized.startswith(prefix) or normalized.split(";")[0].strip() == prefix
        for prefix in TEXT_CONTENT_TYPES
    )


def decode_text(body: bytes, content_type: str) -> str:
    """按 charset(缺省 utf-8)解码;非法字节用替换符,不抛异常。"""

    encoding = charset(content_type) or "utf-8"
    try:
        return body.decode(encoding, errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")


def body_hint(body: bytes, content_type: str) -> str:
    """把错误响应体压成一行短提示(截断,避免撑爆信封)。"""

    text = " ".join(decode_text(body[:4096], content_type).split())
    return text[:ERROR_BODY_CHARS]
