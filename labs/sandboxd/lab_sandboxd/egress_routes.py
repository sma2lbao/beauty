"""Egress audit routes."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Query

from lab_sandboxd.config import EGRESS_EVENTS_MAX_LIMIT
from lab_sandboxd.egress import _audit_stats, _cleanup_audit_events, _read_audit_events
from lab_sandboxd.state import _get

router = APIRouter()


@router.get("/v1/sandboxes/{sid}/egress-events")
async def egress_events(
    sid: str,
    since: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
):
    rec = _get(sid)
    limit = min(limit, EGRESS_EVENTS_MAX_LIMIT)
    events, next_cursor, has_more = await asyncio.to_thread(
        _read_audit_events, rec, since, limit
    )
    return {
        "sandbox_id": rec["id"],
        "caller_sandbox_id": rec.get("caller_sandbox_id", ""),
        "events": events,
        "next_cursor": next_cursor,
        "has_more": has_more,
    }


@router.delete("/v1/sandboxes/{sid}/egress-events")
async def cleanup_egress_events(sid: str, up_to: int = Query(..., ge=0)):
    rec = _get(sid)
    deleted = await asyncio.to_thread(_cleanup_audit_events, rec, up_to)
    return {"deleted": deleted, "cursor": up_to}


@router.get("/v1/sandboxes/{sid}/egress-stats")
async def egress_stats(sid: str):
    rec = _get(sid)
    stats = await asyncio.to_thread(_audit_stats, rec)
    return {
        "sandbox_id": rec["id"],
        "caller_sandbox_id": rec.get("caller_sandbox_id", ""),
        **stats,
    }
