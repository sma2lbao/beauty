"""沙箱生命周期计量查询契约(账号级只读)。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class SandboxUsageGroup(BaseModel):
    """按工作区或网络模式聚合的一组;key 为空表示未归属/未知。"""

    key: str | None = None
    total_ms: int
    sandbox_count: int


class SandboxUsageRead(BaseModel):
    """窗口内 sandboxMs 汇总;by_workspace/by_network 按 total_ms 降序。"""

    start: datetime
    end: datetime
    total_ms: int
    sandbox_count: int
    egress_allow: int = 0
    egress_deny: int = 0
    egress_bytes_in: int = 0
    egress_bytes_out: int = 0
    by_workspace: list[SandboxUsageGroup]
    by_network: list[SandboxUsageGroup]
