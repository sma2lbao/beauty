"""作用域 Git 仓库绑定 API 契约。"""

from __future__ import annotations

import re
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from workspace_service.schemas.sandbox import MAX_SCOPE_KEY_LENGTH, SCOPE_KEY_PATTERN

_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def normalize_repo_path(value: str | None) -> str:
    text = str(value or "/workspace").strip().rstrip("/") or "/"
    if text != "/workspace" and not text.startswith("/workspace/"):
        raise ValueError("path 必须位于 /workspace 下")
    parts = text.split("/")
    if ".." in parts or "." in parts or "" in parts[1:]:
        raise ValueError("path 不能包含 .. 或空段")
    if any(part == ".git" for part in parts):
        raise ValueError("path 不能指向 .git")
    if len(text) > 256:
        raise ValueError("path 过长")
    return text


class GitRepoPut(BaseModel):
    scope_key: str = Field(
        min_length=1, max_length=MAX_SCOPE_KEY_LENGTH, pattern=SCOPE_KEY_PATTERN
    )
    workspace_id: str | None = Field(default=None, max_length=32)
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
        return normalize_repo_path(value)


class GitRepoSync(BaseModel):
    scope_key: str = Field(
        min_length=1, max_length=MAX_SCOPE_KEY_LENGTH, pattern=SCOPE_KEY_PATTERN
    )
    path: str = Field(default="/workspace", max_length=256)
    ref: str | None = Field(default=None, max_length=200)

    @field_validator("path")
    @classmethod
    def _path(cls, value: str) -> str:
        return normalize_repo_path(value)


class GitRepoRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    scope_key: str
    workspace_id: str | None = None
    path: str
    provider: str
    repository_id: str | None = None
    repository: str
    remote_url: str
    requested_ref: str | None = None
    resolved_commit: str
    branch: str | None = None
    base_commit: str | None = None
    status: str
    size_bytes: int = 0
    last_error: str | None = None
    created_at: datetime
    updated_at: datetime
