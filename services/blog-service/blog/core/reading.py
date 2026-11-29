"""阅读时长估算:与 apps/blog/lib/blog/posts.ts 的算法保持一致。

规则:去掉代码块/图片,把 Markdown 链接还原成锚文本;中文按 350 字/分钟、
英文按 220 词/分钟,合计向上取整,至少 1 分钟。
"""

from __future__ import annotations

import math
import re

_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_CODE_FENCE = re.compile(r"```[\s\S]*?```")
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_WORD = re.compile(r"[A-Za-z0-9]+")


def clean_for_reading(content: str) -> str:
    """去掉不读的片段(代码、图片),链接只保留锚文本。"""
    text = _CODE_FENCE.sub(" ", content)
    text = _IMAGE.sub(" ", text)
    return _LINK.sub(r"\1", text)


def estimate_reading_minutes(content: str) -> int:
    """估算阅读分钟数(中文 350 字/分、英文 220 词/分,至少 1)。"""
    text = clean_for_reading(content)
    cjk = len(_CJK.findall(text))
    words = len(_WORD.findall(_CJK.sub(" ", text)))
    return max(1, math.ceil(cjk / 350 + words / 220))
