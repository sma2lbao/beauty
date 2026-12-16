"""博客工具输出模型。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

SLUG_PATTERN = r"^[a-z0-9][a-z0-9-]*$"


class ToolOutput(BaseModel):
    """工具结果：data 承载业务 JSON，text 承载操作指引等自由文本。"""

    data: Any = None
    text: str | None = None


class TopicSource(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    url: str | None = Field(default=None, max_length=500)
    author: str | None = Field(default=None, max_length=200)
    license: str | None = Field(default=None, max_length=80)
    license_url: str | None = Field(default=None, max_length=500)
    repo: str | None = Field(default=None, max_length=500)
