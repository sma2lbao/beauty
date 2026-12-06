"""沙箱审计查询契约(账号级只读)。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class SandboxAuditRead(BaseModel):
    """一条审计事实。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    sandbox_id: str | None
    action: str
    status: str
    workspace_id: str | None
    run_id: str | None
    duration_ms: int | None
    detail: dict[str, Any]
    request_id: str | None
    created_at: datetime


class SandboxAuditListRead(BaseModel):
    """分页结果:total 用于前端/运维判断是否还有更多。"""

    items: list[SandboxAuditRead]
    total: int
