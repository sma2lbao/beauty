"""自动化任务端点(P0-2,docs/contracts/automations.md §9)。

业务端点账号隔离、未登录 401;外部触发入口按 trigger token 鉴权,不走账号会话。
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Header, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_orchestrator.api.deps import (
    get_account_id,
    get_session,
    get_settings,
)
from agent_orchestrator.core.config import Settings
from agent_orchestrator.schemas.automations import (
    AutomationCreate,
    AutomationCreated,
    AutomationManualRun,
    AutomationPage,
    AutomationRead,
    AutomationUpdate,
    FireResponse,
    OccurrencePage,
    PreviewRequest,
    PreviewResponse,
    TriggerCreate,
    TriggerRead,
    TriggerSecretRead,
    TriggerUpdate,
)
from agent_orchestrator.services.automations import manage as automations_service
from agent_orchestrator.services.automations.events import fire_api_trigger

router = APIRouter(prefix="/automations", tags=["automations"])
external_router = APIRouter(tags=["automations"])

DBSession = Annotated[AsyncSession, Depends(get_session)]
AccountId = Annotated[str, Depends(get_account_id)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


@router.post("", response_model=AutomationCreated, status_code=status.HTTP_201_CREATED)
async def create_automation(
    payload: AutomationCreate,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
) -> AutomationCreated:
    return await automations_service.create_automation(
        session, account_id, payload, settings
    )


@router.get("", response_model=AutomationPage)
async def list_automations(
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
) -> AutomationPage:
    automations_service.require_enabled(settings)
    return await automations_service.list_automations(
        session,
        account_id,
        limit=limit,
        cursor=cursor,
        status=status_filter,
    )


@router.post("/preview", response_model=PreviewResponse)
async def preview_trigger(
    payload: PreviewRequest,
    settings: SettingsDep,
) -> PreviewResponse:
    automations_service.require_enabled(settings)
    return automations_service.preview_trigger(payload)


@router.get("/{automation_id}", response_model=AutomationRead)
async def get_automation(
    automation_id: str,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
) -> AutomationRead:
    automations_service.require_enabled(settings)
    return await automations_service.get_automation(session, account_id, automation_id)


@router.patch("/{automation_id}", response_model=AutomationRead)
async def update_automation(
    automation_id: str,
    payload: AutomationUpdate,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
) -> AutomationRead:
    return await automations_service.update_automation(
        session, account_id, automation_id, payload, settings
    )


@router.delete("/{automation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def archive_automation(
    automation_id: str,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
) -> Response:
    await automations_service.archive_automation(
        session, account_id, automation_id, settings
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{automation_id}/pause", response_model=AutomationRead)
async def pause_automation(
    automation_id: str,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
) -> AutomationRead:
    return await automations_service.pause_automation(
        session, account_id, automation_id, settings
    )


@router.post("/{automation_id}/resume", response_model=AutomationRead)
async def resume_automation(
    automation_id: str,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
) -> AutomationRead:
    return await automations_service.resume_automation(
        session, account_id, automation_id, settings
    )


@router.post(
    "/{automation_id}/run",
    response_model=AutomationManualRun,
    status_code=status.HTTP_202_ACCEPTED,
)
async def run_automation(
    automation_id: str,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
) -> AutomationManualRun:
    result = await automations_service.run_now(
        session, account_id, automation_id, settings
    )
    return AutomationManualRun.model_validate(result)


@router.get("/{automation_id}/occurrences", response_model=OccurrencePage)
async def list_occurrences(
    automation_id: str,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
) -> OccurrencePage:
    automations_service.require_enabled(settings)
    return await automations_service.list_occurrences(
        session, account_id, automation_id, limit=limit, cursor=cursor
    )


@router.post(
    "/{automation_id}/triggers",
    response_model=TriggerSecretRead,
    status_code=status.HTTP_201_CREATED,
)
async def add_trigger(
    automation_id: str,
    payload: TriggerCreate,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
) -> TriggerSecretRead:
    result, token = await automations_service.add_trigger(
        session, account_id, automation_id, payload, settings
    )
    if isinstance(result, TriggerSecretRead):
        return result
    return TriggerSecretRead(**result.model_dump(), token=token)


@router.patch("/{automation_id}/triggers/{trigger_id}", response_model=TriggerRead)
async def update_trigger(
    automation_id: str,
    trigger_id: str,
    payload: TriggerUpdate,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
) -> TriggerRead:
    return await automations_service.update_trigger(
        session, account_id, automation_id, trigger_id, payload, settings
    )


@router.delete(
    "/{automation_id}/triggers/{trigger_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_trigger(
    automation_id: str,
    trigger_id: str,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
) -> Response:
    await automations_service.delete_trigger(
        session, account_id, automation_id, trigger_id, settings
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{automation_id}/triggers/{trigger_id}/rotate-token",
    response_model=TriggerSecretRead,
)
async def rotate_trigger_token(
    automation_id: str,
    trigger_id: str,
    session: DBSession,
    account_id: AccountId,
    settings: SettingsDep,
) -> TriggerSecretRead:
    return await automations_service.rotate_trigger_token(
        session, account_id, automation_id, trigger_id, settings
    )


@external_router.post(
    "/automation-triggers/{trigger_id}/fire",
    response_model=FireResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def fire_automation_trigger(
    trigger_id: str,
    session: DBSession,
    settings: SettingsDep,
    payload: Annotated[Any, Body()],
    authorization: Annotated[str | None, Header()] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> FireResponse:
    token = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    result = await fire_api_trigger(
        session,
        settings,
        trigger_id=trigger_id,
        token=token,
        idempotency_key=idempotency_key,
        payload=payload,
    )
    return FireResponse.model_validate(result)
