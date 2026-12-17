"""内部出网判定端点:可选的中心化判定入口(同内网/测试/排障)。

跨节点默认模型是创建时下发策略、sandboxd 本地判定;只有 sandboxd 能访问本服务
内部地址时才使用此端点。

- 鉴权只认 `X-Internal-Secret`(不用账号 JWT;调用方是基础设施);
- 按 `sandbox_id` 取策略,`running` 之外一律 409;
- 先做规则匹配,再(可选)解析域名并校验解析结果,解析失败按拒绝处理;
- 拒绝始终写 `sandbox.egress` 审计;允许是否写由配置控制,避免审计体量过大。
"""

from __future__ import annotations

from typing import Annotated

from common.errors import ConflictError, NotFoundError
from common.service_kit.internal_auth import auth_dependencies
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from workspace_service.api.deps import get_session, get_settings
from workspace_service.core.config import Settings
from workspace_service.repositories import CrossAccountSandboxRepository
from workspace_service.schemas.egress import EgressCheckRead, EgressCheckRequest
from workspace_service.services import egress as egress_service
from workspace_service.services import sandbox_audit

router = APIRouter(prefix="/internal", tags=["internal"])

DBSession = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
InternalAuth = auth_dependencies()


@router.post("/egress/check", response_model=EgressCheckRead)
async def check_egress(
    body: EgressCheckRequest,
    session: DBSession,
    settings: SettingsDep,
    _: InternalAuth,
) -> EgressCheckRead:
    """返回 allow/deny 与原因;策略不存在、沙箱未运行或解析失败都拒绝。"""
    record = await CrossAccountSandboxRepository(session).get(body.sandbox_id)
    if record is None:
        raise NotFoundError(
            "sandbox.not_found",
            "沙箱不存在",
            details={"sandbox_id": body.sandbox_id},
        )
    if record.status != "running":
        raise ConflictError(
            "sandbox.not_running",
            "沙箱不在运行中,不能做 egress 判定",
            details={"sandbox_id": record.id, "status": record.status},
        )

    policy = egress_service.policy_spec_from_payload(record.egress_policy)
    decision = egress_service.evaluate_egress(
        record.network, policy, body.host, body.port
    )
    resolved_blocked = False
    if decision.allowed and settings.sandbox_egress_resolve_dns:
        try:
            blocked = await egress_service.resolve_blocked_addresses(
                body.host,
                timeout_seconds=settings.sandbox_egress_dns_timeout_seconds,
            )
        except (OSError, TimeoutError):
            decision = egress_service.EgressDecision(False, "egress.dns_failed")
        else:
            if blocked:
                resolved_blocked = True
                decision = egress_service.EgressDecision(
                    False,
                    "egress.blocked_address",
                    blocked_addresses=blocked,
                )

    if not decision.allowed or settings.sandbox_egress_audit_allowed:
        await sandbox_audit.record(
            session,
            account_id=record.account_id,
            action="sandbox.egress",
            status="success" if decision.allowed else "denied",
            sandbox_id=record.id,
            workspace_id=record.workspace_id,
            run_id=record.run_id,
            detail={
                "host": body.host[:253],
                "port": body.port,
                "allowed": decision.allowed,
                "reason": decision.reason,
                "rule_index": decision.rule_index,
                "resolved_blocked": resolved_blocked,
            },
        )

    return EgressCheckRead(
        allowed=decision.allowed,
        reason=decision.reason,
        rule_index=decision.rule_index,
        rule_host=decision.rule_host,
        resolved_blocked=resolved_blocked,
    )
