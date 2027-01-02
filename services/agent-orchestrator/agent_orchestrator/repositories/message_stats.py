"""对话消息统计仓储:按会话/用户消息查统计快照。"""

from __future__ import annotations

from database.repository import AccountRepository

from agent_orchestrator.models.conversations import ChatMessageStats


class MessageStatsRepository(AccountRepository[ChatMessageStats]):
    model = ChatMessageStats
    not_found_code = "conversation.not_found"
    not_found_message = "统计不存在"

    async def list_for_conversation(
        self, account_id: str, conversation_id: str
    ) -> list[ChatMessageStats]:
        """会话内全部统计快照,按写入顺序升序。"""
        return await self.list_scoped(
            account_id,
            ChatMessageStats.conversation_id == conversation_id,
            order_by=[ChatMessageStats.created_at, ChatMessageStats.id],
        )

    async def get_for_user_message(
        self, account_id: str, user_message_id: str
    ) -> ChatMessageStats | None:
        """一轮唯一键(account_id + user_message_id)对应的统计行。"""
        rows = await self.list_scoped(
            account_id,
            ChatMessageStats.user_message_id == user_message_id,
            limit=1,
        )
        return rows[0] if rows else None
