"""沙箱生命周期计量查询:账号级只读,默认最近 30 天。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated

from common.errors import AppError
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from workspace_service.api.deps import get_account_id, get_session
from workspace_service.schemas.usage import SandboxUsageGroup, SandboxUsageRead
from workspace_service.services import sandbox_usage

router = APIRouter(prefix="/sandbox-usage", tags=["sandbox-usage"])

DBSession = Annotated[AsyncSession, Depends(get_session)]
AccountId = Annotated[str, Depends(get_account_id)]

DEFAULT_WINDOW = timedelta(days=30)


@router.get("", response_model=SandboxUsageRead)
async def get_sandbox_usage(
    session: DBSession,
    account_id: AccountId,
    start: Annotated[datetime | None, Query(alias="from")] = None,
    end: Annotated[datetime | None, Query(alias="to")] = None,
    workspace_id: Annotated[str | None, Query(max_length=32)] = None,
) -> SandboxUsageRead:
    """窗口内 sandboxMs 汇总(按结束时间过滤),含工作区与网络模式拆分。"""
    window_end = end or datetime.now(UTC)
    window_start = start or (window_end - DEFAULT_WINDOW)
    if window_start > window_end:
        raise AppError("sandbox_usage.bad_window", "from 不能晚于 to")
    data = await sandbox_usage.summarize(
        session,
        account_id,
        start=window_start,
        end=window_end,
        workspace_id=workspace_id,
    )
    return SandboxUsageRead(
        start=window_start,
        end=window_end,
        total_ms=data["total_ms"],
        sandbox_count=data["sandbox_count"],
        egress_allow=data["egress_allow"],
        egress_deny=data["egress_deny"],
        egress_bytes_in=data["egress_bytes_in"],
        egress_bytes_out=data["egress_bytes_out"],
        by_workspace=[
            SandboxUsageGroup(
                key=item["key"],
                total_ms=item["total_ms"],
                sandbox_count=item["sandbox_count"],
            )
            for item in data["by_workspace"]
        ],
        by_network=[
            SandboxUsageGroup(
                key=item["key"],
                total_ms=item["total_ms"],
                sandbox_count=item["sandbox_count"],
            )
            for item in data["by_network"]
        ],
    )
