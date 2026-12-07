"""沙箱出网判定契约(内部端点,sandboxd egress proxy 调用)。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class EgressCheckRequest(BaseModel):
    """一次连接前的判定请求;host 只写域名,不写 URL。"""

    sandbox_id: str = Field(min_length=1, max_length=32)
    host: str = Field(min_length=1, max_length=253)
    port: int = Field(default=443, ge=1, le=65535)


class EgressCheckRead(BaseModel):
    """判定结果;拒绝原因可直接用于代理日志与审计。"""

    allowed: bool
    reason: str
    rule_index: int | None = None
    rule_host: str | None = None
    resolved_blocked: bool = False
