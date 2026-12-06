"""沙箱审计写入:成功动作与业务同事务,失败动作用独立短事务。

- 成功:调用方的 session(业务回滚则审计一起回滚,不会留下"实际没发生"的账);
- 失败:业务异常会让请求级 session_scope 回滚,因此用 `session_factory` 开
  独立短事务写入;审计写失败只告警,不改变原异常结论。

`detail` 只放元数据:argv 截断、env 只留键名、错误码;不落 env 值/密钥。
"""

from __future__ import annotations

from typing import Any

from common.logging import current_context, get_logger
from database.session import session_scope
from sqlalchemy.ext.asyncio import AsyncSession

from workspace_service.models.audit import SandboxAuditEvent
from workspace_service.models.sandbox import SandboxInstance
from workspace_service.repositories import SandboxAuditRepository

log = get_logger("workspace.sandbox_audit")

#: 单条审计最多保留多少 argv 项/字符,以及 env 键名个数(防大参数撑爆审计行)
MAX_ARGV_ITEMS = 32
MAX_ARGV_CHARS = 200
MAX_ENV_KEYS = 32


def _request_id() -> str | None:
    value = current_context().get("request_id")
    return str(value) if value else None


def _clip(value: str) -> str:
    return value[:MAX_ARGV_CHARS]


def create_detail(
    record: SandboxInstance, *, scope_key: str | None = None
) -> dict[str, Any]:
    """创建成功的上下文(镜像沙箱行,便于事后对账)。"""
    return {
        "kind": record.kind,
        "provider": record.provider,
        "image": record.image,
        "network": record.network,
        "cpus": record.cpus,
        "memory_mb": record.memory_mb,
        "ttl_seconds": (record.meta or {}).get("ttl_seconds"),
        "scope_key": scope_key,
    }


def exec_detail(
    argv: list[str],
    *,
    cwd: str | None,
    env: dict[str, str],
    exit_code: int | None = None,
    truncated: bool | None = None,
    error_code: str | None = None,
) -> dict[str, Any]:
    """执行上下文:argv 截断、env 只记键名。"""
    detail: dict[str, Any] = {
        "argv": [_clip(item) for item in argv[:MAX_ARGV_ITEMS]],
        "cwd": cwd,
        "env_keys": sorted(env)[:MAX_ENV_KEYS],
    }
    if len(argv) > MAX_ARGV_ITEMS:
        detail["argv_truncated"] = True
    if exit_code is not None:
        detail["exit_code"] = exit_code
    if truncated is not None:
        detail["truncated"] = truncated
    if error_code is not None:
        detail["error_code"] = error_code
    return detail


async def record(
    session: AsyncSession,
    *,
    account_id: str,
    action: str,
    status: str = "success",
    sandbox_id: str | None = None,
    workspace_id: str | None = None,
    run_id: str | None = None,
    duration_ms: int | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    """写一条审计;调用方负责事务边界(成功路径与业务同事务)。"""
    await SandboxAuditRepository(session).add(
        SandboxAuditEvent(
            account_id=account_id,
            action=action,
            status=status,
            sandbox_id=sandbox_id,
            workspace_id=workspace_id,
            run_id=run_id,
            duration_ms=duration_ms,
            detail=detail or {},
            request_id=_request_id(),
        )
    )


async def record_isolated(
    session_factory: Any,
    *,
    account_id: str,
    action: str,
    status: str = "failure",
    sandbox_id: str | None = None,
    workspace_id: str | None = None,
    run_id: str | None = None,
    duration_ms: int | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    """失败路径:独立短事务写审计;写不进去只告警,不覆盖原异常。"""
    try:
        async with session_scope(session_factory) as session:
            await record(
                session,
                account_id=account_id,
                action=action,
                status=status,
                sandbox_id=sandbox_id,
                workspace_id=workspace_id,
                run_id=run_id,
                duration_ms=duration_ms,
                detail=detail,
            )
    except Exception:  # noqa: BLE001 - 审计失败不改变业务结论
        log.warning("sandbox_audit_failed", exc_info=True)
