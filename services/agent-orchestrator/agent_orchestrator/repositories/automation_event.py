"""自动化事件信封仓储:幂等写入、未处理扫描、回填与保留期清理。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from database.repository import AccountRepository
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from agent_orchestrator.models.automation import AutomationEvent


def _dialect_name(session: Any) -> str:
    bind = session.get_bind()
    return getattr(getattr(bind, "dialect", None), "name", "")


class AutomationEventRepository(AccountRepository[AutomationEvent]):
    model = AutomationEvent
    not_found_code = "automation.event_not_found"
    not_found_message = "事件不存在"
    id_detail_key = "event_id"

    async def get_by_provider(
        self, account_id: str, source: str, provider_event_id: str
    ) -> AutomationEvent | None:
        return await self.session.scalar(
            self.scoped(
                account_id,
                AutomationEvent.source == source,
                AutomationEvent.provider_event_id == provider_event_id,
            )
        )

    async def insert_if_absent(
        self,
        *,
        account_id: str,
        source: str,
        provider_event_id: str,
        event_type: str,
        payload: dict[str, Any],
        source_run_id: str | None = None,
        target_trigger_id: str | None = None,
        event_id: str | None = None,
        created_at: datetime | None = None,
    ) -> tuple[AutomationEvent, bool]:
        """幂等写事件信封;冲突时返回已存在行(duplicate=False 语义区分由调用方)。"""
        moment = created_at or datetime.now(UTC)
        values: dict[str, Any] = {
            "id": event_id or uuid4().hex,
            "account_id": account_id,
            "source": source,
            "provider_event_id": provider_event_id,
            "event_type": event_type,
            "source_run_id": source_run_id,
            "target_trigger_id": target_trigger_id,
            "payload": payload or {},
            "processed_at": None,
            "created_at": moment,
            "updated_at": moment,
        }
        dialect = _dialect_name(self.session)
        inserted = False
        if dialect in ("postgresql", "sqlite"):
            factory = pg_insert if dialect == "postgresql" else sqlite_insert
            statement = (
                factory(AutomationEvent)
                .values(**values)
                .on_conflict_do_nothing(
                    index_elements=["account_id", "source", "provider_event_id"]
                )
            )
            result = await self.session.execute(statement)
            inserted = bool(result.rowcount)
        else:
            exists = await self.get_by_provider(account_id, source, provider_event_id)
            if exists is None:
                self.session.add(AutomationEvent(**values))
                await self.session.flush()
                inserted = True
        row = await self.get_by_provider(account_id, source, provider_event_id)
        if row is None:
            # 极端情况下 flush 失败且方言不支持 returning;重新查询应能拿到
            raise RuntimeError("automation event insert failed")
        return row, inserted

    async def list_unprocessed(self, *, limit: int = 50) -> list[AutomationEvent]:
        statement = (
            select(AutomationEvent)
            .where(AutomationEvent.processed_at.is_(None))
            .order_by(AutomationEvent.created_at, AutomationEvent.id)
            .limit(limit)
        )
        return list(await self.session.scalars(statement))

    async def mark_processed(self, event_id: str, now: datetime) -> bool:
        result = await self.session.execute(
            update(AutomationEvent)
            .where(
                AutomationEvent.id == event_id,
                AutomationEvent.processed_at.is_(None),
            )
            .values(processed_at=now)
        )
        return bool(result.rowcount)

    async def purge_processed_before(self, cutoff: datetime) -> int:
        from sqlalchemy import delete

        result = await self.session.execute(
            delete(AutomationEvent).where(
                AutomationEvent.processed_at.is_not(None),
                AutomationEvent.created_at < cutoff,
            )
        )
        return int(result.rowcount or 0)
