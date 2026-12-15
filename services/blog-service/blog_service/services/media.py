"""图片上传与读取:元数据入库,二进制落对象存储。

- 只接受 png/jpeg/gif/webp,并按文件头校验(不信任客户端 content_type);
- 单张上限 BLOG__MEDIA_MAX_BYTES(默认 5MB),Base64 先按编码长度拒绝,
  避免把超大请求解进内存;
- key 形如 `media/<uuid32>.<suffix>`,写入后不可变;公开读取带长缓存与
  ETag(sha256),便于浏览器/网关直接命中;
- 删除走软删(deleted_at),公开读取立即 404。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import re
from dataclasses import dataclass
from uuid import uuid4

from common.artifacts import ArtifactStore
from common.errors import AppError, NotFoundError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from blog_service.core.config import Settings
from blog_service.models.blog import VISIBILITY_PRIVATE, VISIBILITY_PUBLIC, Media

KEY_PATTERN = re.compile(r"^media/[a-f0-9]{32}\.(png|jpg|gif|webp)$")
_SAFE_CONTENT_TYPES = {
    "image/png": (".png", (b"\x89PNG\r\n\x1a\n",)),
    "image/jpeg": (".jpg", (b"\xff\xd8\xff",)),
    "image/gif": (".gif", (b"GIF87a", b"GIF89a")),
    "image/webp": (".webp", (b"RIFF",)),
}


class MediaTooLargeError(AppError):
    """图片超过配置上限。"""

    status = 413


class MediaUnavailableError(AppError):
    """没有可用的对象存储后端。"""

    status = 503


@dataclass(frozen=True)
class ImagePayload:
    data: bytes
    content_type: str
    suffix: str
    filename: str


def max_base64_length(max_bytes: int) -> int:
    return 4 * ((max_bytes + 2) // 3)


def normalize_content_type(value: str) -> str:
    return value.split(";", 1)[0].strip().lower()


def _decode_base64(value: str, max_bytes: int) -> bytes:
    compact = "".join(value.split())
    if not compact:
        raise _content_invalid("图片内容为空")
    if len(compact) > max_base64_length(max_bytes):
        raise MediaTooLargeError(
            "blog.media_too_large",
            f"图片超过 {max_bytes} 字节上限",
            details={"max_bytes": max_bytes},
        )
    try:
        data = base64.b64decode(compact, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise _content_invalid("content_base64 不是合法的 Base64") from exc
    if len(data) > max_bytes:
        raise MediaTooLargeError(
            "blog.media_too_large",
            f"图片超过 {max_bytes} 字节上限",
            details={"max_bytes": max_bytes},
        )
    return data


def _looks_like(data: bytes, content_type: str) -> bool:
    entry = _SAFE_CONTENT_TYPES.get(content_type)
    if entry is None:
        return False
    _, magics = entry
    if content_type == "image/webp":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    return any(data.startswith(magic) for magic in magics)


def _sanitize_filename(filename: str, suffix: str) -> str:
    name = filename.replace("\\", "/").split("/")[-1].strip()
    return (name or f"image{suffix}")[:255]


def prepare_image(
    *,
    filename: str,
    content_type: str,
    content_base64: str,
    max_bytes: int,
) -> ImagePayload:
    """解码并校验图片;失败抛 400/413。"""
    normalized = normalize_content_type(content_type)
    if normalized not in _SAFE_CONTENT_TYPES:
        raise AppError(
            "blog.media_type_unsupported",
            "只支持 PNG/JPEG/GIF/WebP 图片",
            details={
                "content_type": normalized,
                "allowed": sorted(_SAFE_CONTENT_TYPES),
            },
        )
    data = _decode_base64(content_base64, max_bytes)
    if not _looks_like(data, normalized):
        raise _content_invalid("文件内容与 content_type 不匹配")
    suffix = _SAFE_CONTENT_TYPES[normalized][0]
    return ImagePayload(
        data=data,
        content_type=normalized,
        suffix=suffix,
        filename=_sanitize_filename(filename, suffix),
    )


def public_url(settings: Settings, key: str) -> str:
    return f"{settings.public_media_base_url.rstrip('/')}/{key}"


def url_for(settings: Settings, record: Media) -> str:
    """按可见性生成图片地址:私有图片经博客同源私有媒体代理读取。"""
    if record.visibility == VISIBILITY_PRIVATE:
        return f"{settings.site_url.rstrip('/')}/api/media/{record.key}"
    return public_url(settings, record.key)


async def upload_image(
    session: AsyncSession,
    store: ArtifactStore | None,
    settings: Settings,
    *,
    account_id: str,
    filename: str,
    content_type: str,
    content_base64: str,
    visibility: str = VISIBILITY_PUBLIC,
) -> Media:
    if store is None:
        raise MediaUnavailableError(
            "blog.media_unavailable", "未配置对象存储,图片上传不可用"
        )
    image = prepare_image(
        filename=filename,
        content_type=content_type,
        content_base64=content_base64,
        max_bytes=settings.media_max_bytes,
    )
    key = f"media/{uuid4().hex}{image.suffix}"
    await store.put(key, image.data, content_type=image.content_type)
    record = Media(
        key=key,
        filename=image.filename,
        content_type=image.content_type,
        size_bytes=len(image.data),
        sha256=hashlib.sha256(image.data).hexdigest(),
        visibility=visibility,
        account_id=account_id,
    )
    session.add(record)
    await session.flush()
    return record


async def get_image(
    session: AsyncSession,
    store: ArtifactStore | None,
    key: str,
    *,
    include_private: bool = False,
) -> tuple[Media, bytes]:
    if not KEY_PATTERN.match(key):
        raise _not_found(key)
    if store is None:
        raise MediaUnavailableError(
            "blog.media_unavailable", "未配置对象存储,图片读取不可用"
        )
    criteria = [Media.key == key, Media.deleted_at.is_(None)]
    if not include_private:
        criteria.append(Media.visibility == VISIBILITY_PUBLIC)
    record = await session.scalar(select(Media).where(*criteria))
    if record is None:
        raise _not_found(key)
    data = await store.get(key)
    if data is None:
        raise _not_found(key)
    return record, data


def _content_invalid(message: str) -> AppError:
    return AppError("blog.media_content_invalid", message)


def _not_found(key: str) -> NotFoundError:
    return NotFoundError("blog.media_not_found", "图片不存在", details={"key": key})
