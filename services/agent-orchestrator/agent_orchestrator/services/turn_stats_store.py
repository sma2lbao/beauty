"""统计快照的持久化与会话聚合读取。

统计是观测数据:写入与业务回复同一短事务(编辑重发/重新生成复用同一 user
消息时原地更新);读取按账号隔离,旧数据没有快照时聚合结果自然为空。
"""

from __future__ import annotations

from typing import Any

from database.session import session_scope
from sqlalchemy import or_
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_orchestrator.models.conversations import ChatMessageStats
from agent_orchestrator.repositories import MessageStatsRepository
from agent_orchestrator.services.turn_stats import aggregate_conversation_stats


def stats_row_to_payload(row: ChatMessageStats) -> dict[str, Any]:
    """ORM 行 → 与 SSE stats 帧/会话聚合一致的 JSON 形状。"""
    prompt = int(row.prompt_tokens or 0)
    cache_read = int(row.cache_read_tokens or 0)
    cache_write = int(row.cache_write_tokens or 0)
    completion = int(row.completion_tokens or 0)
    total = int(row.total_tokens or 0)
    context: dict[str, Any] | None = None
    if row.context_used_tokens is not None or row.context_breakdown is not None:
        window = row.context_window_tokens
        used = row.context_used_tokens
        context = {
            "used_tokens": used,
            "window_tokens": window,
            "ratio": (round(used / window, 4) if used is not None and window else None),
            "breakdown": row.context_breakdown,
        }
    return {
        "model": row.model or "unknown",
        "calls": int(row.calls or 0),
        "tool_calls": int(row.tool_calls or 0),
        "ttft_ms": row.ttft_ms,
        "first_text_ms": row.first_text_ms,
        "model_ms": int(row.model_ms or 0),
        "tool_ms": int(row.tool_ms or 0),
        "generation_ms": row.generation_ms,
        "generated_tokens": int(row.generated_tokens or 0),
        "tps": row.tps,
        "tokens": {
            "prompt": prompt,
            "completion": completion,
            "total": total,
            "cache_read": cache_read,
            "cache_write": cache_write,
            "uncached_input": max(0, prompt - cache_read - cache_write),
            "cache_hit_rate": (round(cache_read / prompt, 4) if prompt > 0 else None),
            "cost_usd": row.cost_usd,
        },
        "context": context,
        "by_model": list(row.by_model or []),
    }


def _apply_payload(row: ChatMessageStats, payload: dict[str, Any]) -> None:
    tokens = payload.get("tokens") or {}
    context = payload.get("context") or {}
    row.model = str(payload.get("model") or "unknown")
    row.calls = int(payload.get("calls") or 0)
    row.tool_calls = int(payload.get("tool_calls") or 0)
    row.prompt_tokens = int(tokens.get("prompt") or 0)
    row.completion_tokens = int(tokens.get("completion") or 0)
    row.total_tokens = int(tokens.get("total") or 0)
    row.cache_read_tokens = int(tokens.get("cache_read") or 0)
    row.cache_write_tokens = int(tokens.get("cache_write") or 0)
    row.cost_usd = tokens.get("cost_usd")
    row.ttft_ms = payload.get("ttft_ms")
    row.first_text_ms = payload.get("first_text_ms")
    row.model_ms = int(payload.get("model_ms") or 0)
    row.tool_ms = int(payload.get("tool_ms") or 0)
    row.generation_ms = payload.get("generation_ms")
    row.generated_tokens = int(payload.get("generated_tokens") or 0)
    row.tps = payload.get("tps")
    row.context_used_tokens = context.get("used_tokens")
    row.context_window_tokens = context.get("window_tokens")
    row.context_breakdown = context.get("breakdown")
    row.by_model = list(payload.get("by_model") or [])


async def save_turn_stats(
    session: AsyncSession,
    *,
    account_id: str,
    conversation_id: str,
    user_message_id: str,
    assistant_message_id: str | None,
    run_id: str | None,
    stats: dict[str, Any],
) -> ChatMessageStats:
    """按 (account_id, user_message_id) upsert 一轮统计快照。"""
    repository = MessageStatsRepository(session)
    row = await repository.get_for_user_message(account_id, user_message_id)
    if row is None:
        row = ChatMessageStats(
            account_id=account_id,
            conversation_id=conversation_id,
            user_message_id=user_message_id,
            assistant_message_id=assistant_message_id,
            run_id=run_id,
        )
        _apply_payload(row, stats)
        return await repository.add(row)
    row.conversation_id = conversation_id
    row.assistant_message_id = assistant_message_id
    row.run_id = run_id
    _apply_payload(row, stats)
    await session.flush()
    return row


async def persist_turn_stats(
    factory: async_sessionmaker[AsyncSession],
    *,
    account_id: str,
    conversation_id: str,
    user_message_id: str,
    assistant_message_id: str | None,
    run_id: str | None,
    stats: dict[str, Any],
) -> None:
    """独立短事务写统计(无 assistant 回复的失败轮用)。"""
    async with session_scope(factory) as session:
        await save_turn_stats(
            session,
            account_id=account_id,
            conversation_id=conversation_id,
            user_message_id=user_message_id,
            assistant_message_id=assistant_message_id,
            run_id=run_id,
            stats=stats,
        )


async def delete_stats_for_messages(
    session: AsyncSession, account_id: str, message_ids: list[str]
) -> int:
    """删除与这些消息关联的统计(编辑重发/重新生成丢弃旧轮时显式清理)。"""
    if not message_ids:
        return 0
    return await MessageStatsRepository(session).delete_where(
        account_id,
        or_(
            ChatMessageStats.user_message_id.in_(message_ids),
            ChatMessageStats.assistant_message_id.in_(message_ids),
        ),
    )


async def message_stats_map(
    session: AsyncSession, account_id: str, conversation_id: str
) -> dict[str, dict[str, Any]]:
    """assistant_message_id → 统计 payload;用于消息回放挂载。"""
    rows = await MessageStatsRepository(session).list_for_conversation(
        account_id, conversation_id
    )
    return {
        row.assistant_message_id: stats_row_to_payload(row)
        for row in rows
        if row.assistant_message_id
    }


async def conversation_stats_payload(
    session: AsyncSession, account_id: str, conversation_id: str
) -> dict[str, Any]:
    """会话级聚合:token/耗时求和、TTFT 平均、加权 TPS、最新上下文快照。"""
    rows = await MessageStatsRepository(session).list_for_conversation(
        account_id, conversation_id
    )
    turns = [stats_row_to_payload(row) for row in rows]
    completed = sum(1 for row in rows if row.assistant_message_id is not None)
    return aggregate_conversation_stats(
        conversation_id, turns, completed_turns=completed
    )
