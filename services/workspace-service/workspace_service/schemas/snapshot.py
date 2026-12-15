"""会话工作区快照 API 契约。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from workspace_service.schemas.sandbox import MAX_SCOPE_KEY_LENGTH, SCOPE_KEY_PATTERN


class WorkspaceSnapshotCheckpoint(BaseModel):
    """触发一次 checkpoint(通常由 orchestrator 在 run 边界调用)。"""

    scope_key: str = Field(
        min_length=1,
        max_length=MAX_SCOPE_KEY_LENGTH,
        pattern=SCOPE_KEY_PATTERN,
    )
    run_id: str | None = Field(default=None, max_length=32)
    workspace_id: str | None = Field(default=None, max_length=32)


class WorkspaceMetaEntry(BaseModel):
    path: str
    size_bytes: int = 0
    modified: float | None = None
    kind: str = "file"


class WorkspaceSnapshotRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    scope_key: str
    workspace_id: str | None = None
    run_id: str | None = None
    version: int
    mode: str
    storage: str
    size_bytes: int
    sha256: str
    entry_count: int
    truncated: bool
    manifest: list[WorkspaceMetaEntry] = Field(default_factory=list)
    repos: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    expires_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
