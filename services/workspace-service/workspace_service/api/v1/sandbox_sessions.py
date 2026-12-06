"""持久 shell 会话端点(§7 阶段 B / P1)。

从 `sandboxes.py` 拆出(W5 行数治理):会话生命周期与一次性 exec 是两套
契约,拆开后两个模块都低于 500 行门禁;URL 仍是 `/v1/sandboxes/{id}/sessions`。
"""

from __future__ import annotations

from typing import Annotated

from common.errors import AppError
from database.session import session_scope
from fastapi import APIRouter, Depends, Header, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from workspace_service.api.deps import (
    get_account_id,
    get_sandbox_provider,
    get_session,
    get_settings,
    get_shell_sessions,
)
from workspace_service.core.config import Settings
from workspace_service.models.sandbox import SandboxInstance
from workspace_service.schemas.sandbox import (
    DEFAULT_CWD,
    SandboxSessionCreate,
    SandboxSessionInput,
    SandboxSessionRead,
)
from workspace_service.services import sandbox as sandbox_service
from workspace_service.services.sandbox_provider import SandboxProvider
from workspace_service.services.shell_sessions import (
    ShellSessionManager,
    iter_sse_frames,
)

router = APIRouter(prefix="/sandboxes", tags=["sandboxes"])

DBSession = Annotated[AsyncSession, Depends(get_session)]
AccountId = Annotated[str, Depends(get_account_id)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
ProviderDep = Annotated[SandboxProvider, Depends(get_sandbox_provider)]
ShellSessionsDep = Annotated[ShellSessionManager, Depends(get_shell_sessions)]

#: 沙箱已不可用(过期/停止/失败)时,其内存里的 shell 会话一并关闭再抛错。
_UNUSABLE_CODES = frozenset({"sandbox.expired", "sandbox.stopped", "sandbox.failed"})

_SSE_HEADERS = {
    "Cache-Control": "no-store",
    "X-Accel-Buffering": "no",
    "Connection": "keep-alive",
}


async def _usable_sandbox(
    session: AsyncSession,
    account_id: str,
    sandbox_id: str,
    provider: SandboxProvider,
    settings: Settings,
    shell_sessions: ShellSessionManager,
) -> SandboxInstance:
    """取可用沙箱并续期;不可用时先关掉它残留的 shell 会话,再抛原错误。"""
    try:
        record = await sandbox_service.require_usable_sandbox(
            session, account_id, sandbox_id, provider
        )
    except AppError as exc:
        if exc.code in _UNUSABLE_CODES:
            # 过期/停止/失败:运行时已经没了,内存里的会话只会等不到 EOF
            await shell_sessions.close_sandbox(account_id, sandbox_id)
        raise
    sandbox_service.renew_sandbox(record, settings)
    return record


def _parse_last_event_id(value: str | None) -> int | None:
    """SSE 断线续传游标:Last-Event-ID 是上一次收到的事件 seq(非负整数)。"""
    if value is None or not value.strip():
        return None
    text = value.strip()
    try:
        cursor = int(text)
    except ValueError as exc:
        raise AppError(
            "sandbox.bad_cursor",
            "Last-Event-ID 必须是整数",
            details={"last_event_id": text[:64]},
        ) from exc
    if cursor < 0:
        raise AppError(
            "sandbox.bad_cursor",
            "Last-Event-ID 不能为负数",
            details={"last_event_id": text[:64]},
        )
    return cursor


@router.post(
    "/{sandbox_id}/sessions",
    response_model=SandboxSessionRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_sandbox_session(
    sandbox_id: str,
    body: SandboxSessionCreate,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
    provider: ProviderDep,
    shell_sessions: ShellSessionsDep,
) -> SandboxSessionRead:
    """开持久 shell 会话:microsandbox 走真 TTY,local 走 POSIX pty。

    会话活到显式 DELETE / 空闲超时 / 沙箱被销毁——不随 HTTP 请求结束而结束。
    """
    record = await _usable_sandbox(
        session, account_id, sandbox_id, provider, settings, shell_sessions
    )
    info = await shell_sessions.open(
        account_id=account_id,
        sandbox_id=sandbox_id,
        runtime_name=record.external_name,
        provider=provider,
        cwd=body.cwd or DEFAULT_CWD,
        cols=body.cols,
        rows=body.rows,
    )
    return SandboxSessionRead(
        session_id=info.session_id,
        sandbox_id=info.sandbox_id,
        cwd=info.cwd,
        created_at=info.created_at,
    )


@router.post(
    "/{sandbox_id}/sessions/{session_id}/input",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def write_sandbox_session_input(
    sandbox_id: str,
    session_id: str,
    body: SandboxSessionInput,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
    provider: ProviderDep,
    shell_sessions: ShellSessionsDep,
) -> Response:
    """向会话 stdin 写文本(UTF-8 编码,单次上限 8KB)。"""
    await _usable_sandbox(
        session, account_id, sandbox_id, provider, settings, shell_sessions
    )
    await shell_sessions.write(
        account_id=account_id,
        sandbox_id=sandbox_id,
        session_id=session_id,
        data=body.data.encode("utf-8"),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{sandbox_id}/sessions/{session_id}/stream")
async def stream_sandbox_session(
    request: Request,
    sandbox_id: str,
    session_id: str,
    account_id: AccountId,
    settings: SettingsDep,
    provider: ProviderDep,
    shell_sessions: ShellSessionsDep,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    """SSE 输出流:先回放环形缓冲(支持 Last-Event-ID 续传),再跟随实时输出。

    这里刻意不用 DBSession 依赖:yield 依赖在 StreamingResponse 期间一直存活,
    长连接会把一个数据库连接/事务挂 30 分钟以上。改成先用短事务校验沙箱,
    校验完立刻归还连接,再开始流式输出。
    """
    cursor = _parse_last_event_id(last_event_id)
    factory = request.app.state.session_factory
    async with session_scope(factory) as db:
        await _usable_sandbox(
            db, account_id, sandbox_id, provider, settings, shell_sessions
        )
    # 订阅前先判归属:会话在别的实例上时给出明确 409,而不是回放空后静默结束;
    # 持有实例已消失则由这里接管(provider 支持时输出接着往下走)
    await shell_sessions.ensure(
        account_id=account_id, sandbox_id=sandbox_id, session_id=session_id
    )
    backlog, queue = shell_sessions.subscribe(
        account_id=account_id,
        sandbox_id=sandbox_id,
        session_id=session_id,
        after=cursor,
    )
    frames = iter_sse_frames(
        backlog,
        queue,
        heartbeat_seconds=settings.sandbox_shell_heartbeat_seconds,
        on_close=lambda: shell_sessions.unsubscribe(
            account_id=account_id,
            sandbox_id=sandbox_id,
            session_id=session_id,
            queue=queue,
        ),
    )
    return StreamingResponse(
        frames, media_type="text/event-stream", headers=_SSE_HEADERS
    )


@router.delete(
    "/{sandbox_id}/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_sandbox_session(
    sandbox_id: str,
    session_id: str,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
    provider: ProviderDep,
    shell_sessions: ShellSessionsDep,
) -> Response:
    """关闭会话(幂等):未知会话 404,重复关闭仍 204。"""
    await _usable_sandbox(
        session, account_id, sandbox_id, provider, settings, shell_sessions
    )
    await shell_sessions.close(
        account_id=account_id, sandbox_id=sandbox_id, session_id=session_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
