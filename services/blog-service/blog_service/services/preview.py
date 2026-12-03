"""草稿预览链接:HMAC 签名的短时 token。

设计:

- 预览是**管理面签发**的能力,不引入账号会话:token 里只带 slug 与过期时间,
  签名密钥是服务端配置(BLOG__PREVIEW_SECRET),浏览器拿到链接即可看预览;
- token 形如 `<exp_unix>.<hmac_hex>`,HMAC-SHA256 的消息是
  `blog-preview:<slug>:<exp>`,slug 参与签名 → 链接不能换 slug 复用;
- 密钥留空 = 功能关闭(fail closed),公开预览接口返回 503。
"""

from __future__ import annotations

import hashlib
import hmac
import time

from common.errors import AppError, PermissionDeniedError

from blog_service.core.config import Settings

_SIGNATURE_PREFIX = "blog-preview"


class PreviewDisabledError(AppError):
    """未配置预览密钥:功能关闭。"""

    status = 503


class PreviewTokenError(PermissionDeniedError):
    """token 缺失/签名不符/已过期。"""


def _now() -> int:
    return int(time.time())


def _sign(secret: str, slug: str, expires_at: int) -> str:
    message = f"{_SIGNATURE_PREFIX}:{slug}:{expires_at}".encode()
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def issue_preview_token(
    settings: Settings, slug: str, *, now: int | None = None
) -> tuple[str, int]:
    """签发 (token, expires_at)。未配置密钥时抛 PreviewDisabledError。"""
    if not settings.preview_secret:
        raise PreviewDisabledError(
            "blog.preview_disabled",
            "草稿预览未启用(缺少 BLOG__PREVIEW_SECRET)",
        )
    expires_at = (now if now is not None else _now()) + settings.preview_ttl_seconds
    return (
        f"{expires_at}.{_sign(settings.preview_secret, slug, expires_at)}",
        expires_at,
    )


def verify_preview_token(
    settings: Settings, slug: str, token: str, *, now: int | None = None
) -> None:
    """校验 token;失败抛 403 blog.preview_token_invalid,密钥缺失抛 503。"""
    if not settings.preview_secret:
        raise PreviewDisabledError(
            "blog.preview_disabled",
            "草稿预览未启用(缺少 BLOG__PREVIEW_SECRET)",
        )
    expires_part, separator, signature = token.partition(".")
    if not separator or not expires_part.isdigit() or not signature:
        raise _invalid()
    expires_at = int(expires_part)
    expected = _sign(settings.preview_secret, slug, expires_at)
    if not hmac.compare_digest(expected, signature):
        raise _invalid()
    if expires_at < (now if now is not None else _now()):
        raise _invalid(details={"expired": True})


def _invalid(*, details: dict | None = None) -> PreviewTokenError:
    return PreviewTokenError(
        "blog.preview_token_invalid",
        "预览链接无效或已过期",
        details=details or {},
    )
