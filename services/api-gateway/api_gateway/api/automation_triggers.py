"""公开自动化 API 触发器入口:只做透传,鉴权由 trigger token 在 orchestrator 完成。"""

from __future__ import annotations

from typing import Annotated
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, Request, Response

from api_gateway.api.deps import get_client, get_settings
from api_gateway.core.config import Settings

router = APIRouter(tags=["automation-triggers"])


@router.post("/api/v1/automation-triggers/{trigger_id}/fire")
async def fire_automation_trigger(
    trigger_id: str,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    client: Annotated[httpx.AsyncClient, Depends(get_client)],
) -> Response:
    headers: dict[str, str] = {}
    for name in ("authorization", "content-type", "idempotency-key", "accept"):
        value = request.headers.get(name)
        if value:
            headers[name] = value
    url = (
        settings.runtime_base_url.rstrip("/")
        + f"/api/v1/automation-triggers/{quote(trigger_id)}/fire"
    )
    upstream = await client.request(
        "POST",
        url,
        content=await request.body(),
        headers=headers,
    )
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type"),
    )
