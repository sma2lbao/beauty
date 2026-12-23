"""会话/run 的代码仓库引用:创建时冻结,执行前由 prepare 节点 checkout。"""

from __future__ import annotations

import re

from pydantic import BaseModel, Field, field_validator

_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class RepoRef(BaseModel):
    provider: str = Field(default="github", min_length=1, max_length=32)
    repository: str = Field(min_length=3, max_length=200)
    ref: str | None = Field(default=None, max_length=200)
    path: str = Field(default="/workspace", max_length=256)

    @field_validator("repository")
    @classmethod
    def _repo(cls, value: str) -> str:
        if not _REPO_RE.match(value):
            raise ValueError("repository 格式应为 owner/name")
        return value

    @field_validator("path")
    @classmethod
    def _path(cls, value: str) -> str:
        text = value.strip().rstrip("/") or "/"
        if text != "/workspace" and not text.startswith("/workspace/"):
            raise ValueError("path 必须位于 /workspace 下")
        if ".." in text.split("/"):
            raise ValueError("path 不能包含 ..")
        return text
