"""沙箱审计查询:账号级只读,按创建时间倒序分页。"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from workspace_service.api.deps import get_account_id, get_session
from workspace_service.repositories import SandboxAuditRepository
from workspace_service.schemas.audit import SandboxAuditListRead, SandboxAuditRead

router = APIRouter(prefix="/sandbox-audit", tags=["sandbox-audit"])

DBSession = Annotated[AsyncSession, Depends(get_session)]
AccountId = Annotated[str, Depends(get_account_id)]
AuditAction = Literal[
    "sandbox.create", "sandbox.exec", "sandbox.destroy", "sandbox.egress"
]


@router.get("", response_model=SandboxAuditListRead)
async def list_sandbox_audit(
    session: DBSession,
    account_id: AccountId,
    sandbox_id: Annotated[str | None, Query(max_length=32)] = None,
    action: Annotated[AuditAction | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SandboxAuditListRead:
    """本账号的沙箱/销毁/执行审计;可按 sandbox_id 与 action 过滤。"""
    repository = SandboxAuditRepository(session)
    rows = await repository.list_page(
        account_id, sandbox_id=sandbox_id, action=action, limit=limit, offset=offset
    )
    total = await repository.count(account_id, sandbox_id=sandbox_id, action=action)
    return SandboxAuditListRead(
        items=[SandboxAuditRead.model_validate(row) for row in rows],
        total=total,
    )
