"""自动化 occurrence 台账仓储:幂等写入、队列/并发/限流计数、清理。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from database.repository import AccountRepository
from sqlalchemy import and_, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from agent_orchestrator.models.automation import (
    OCCURRENCE_QUEUED,
    OCCURRENCE_RUNNING,
    AutomationOccurrence,
)


def _dialect_name(session: Any) -> str:
    bind = session.get_bind()
    return getattr(getattr(bind, "dialect", None), "name", "")


class AutomationOccurrenceRepository(AccountRepository[AutomationOccurrence]):
    model = AutomationOccurrence
    not_found_code = "automation.occurrence_not_found"
    not_found_message = "触发记录不存在"
    id_detail_key = "occurrence_id"

    async def get_by_dedupe(
        self,
        account_id: str,
        automation_id: str,
        trigger_id: str | None,
        dedupe_key: str,
    ) -> AutomationOccurrence | None:
        criteria: list[Any] = [
            AutomationOccurrence.automation_id == automation_id,
            AutomationOccurrence.dedupe_key == dedupe_key,
        ]
        if trigger_id is None:
            criteria.append(AutomationOccurrence.trigger_id.is_(None))
        else:
            criteria.append(AutomationOccurrence.trigger_id == trigger_id)
        return await self.session.scalar(self.scoped(account_id, *criteria))

    async def insert_if_absent(
        self, *, account_id: str, values: dict[str, Any]
    ) -> tuple[AutomationOccurrence, bool]:
        """幂等写 occurrence;唯一键冲突时返回已存在的行(同事务/多副本安全)。"""
        payload = {
            **values,
            "account_id": account_id,
            "id": values.get("id") or uuid4().hex,
        }
        moment = payload.get("created_at") or datetime.now(UTC)
        payload.setdefault("created_at", moment)
        payload.setdefault("updated_at", moment)
        dialect = _dialect_name(self.session)
        inserted = False
        if dialect in ("postgresql", "sqlite"):
            factory = pg_insert if dialect == "postgresql" else sqlite_insert
            statement = (
                factory(AutomationOccurrence)
                .values(**payload)
                .on_conflict_do_nothing(
                    index_elements=[
                        "account_id",
                        "automation_id",
                        "trigger_id",
                        "dedupe_key",
                    ]
                )
            )
            result = await self.session.execute(statement)
            inserted = bool(result.rowcount)
        else:
            existing = await self.get_by_dedupe(
                account_id,
                payload["automation_id"],
                payload.get("trigger_id"),
                payload["dedupe_key"],
            )
            if existing is None:
                self.session.add(AutomationOccurrence(**payload))
                await self.session.flush()
                inserted = True
        row = await self.get_by_dedupe(
            account_id,
            payload["automation_id"],
            payload.get("trigger_id"),
            payload["dedupe_key"],
        )
        if row is None:
            raise RuntimeError("automation occurrence insert failed")
        return row, inserted

    async def find_coalescible(
        self, automation_id: str, trigger_id: str, since: datetime
    ) -> AutomationOccurrence | None:
        """返回窗口内仍可合并事件的 pending/queued occurrence(最新一条)。"""
        return await self.session.scalar(
            select(AutomationOccurrence)
            .where(
                AutomationOccurrence.automation_id == automation_id,
                AutomationOccurrence.trigger_id == trigger_id,
                AutomationOccurrence.status.in_(("pending", "queued")),
                AutomationOccurrence.created_at >= since,
            )
            .order_by(
                AutomationOccurrence.created_at.desc(),
                AutomationOccurrence.id.desc(),
            )
            .limit(1)
        )

    async def list_recent(
        self,
        account_id: str,
        automation_id: str,
        *,
        limit: int = 50,
        before: tuple[datetime, str] | None = None,
    ) -> list[AutomationOccurrence]:
        criteria: list[Any] = [AutomationOccurrence.automation_id == automation_id]
        if before is not None:
            created_at, occurrence_id = before
            criteria.append(
                or_(
                    AutomationOccurrence.created_at < created_at,
                    and_(
                        AutomationOccurrence.created_at == created_at,
                        AutomationOccurrence.id < occurrence_id,
                    ),
                )
            )
        return await self.list_scoped(
            account_id,
            *criteria,
            limit=limit,
            order_by=[
                AutomationOccurrence.created_at.desc(),
                AutomationOccurrence.id.desc(),
            ],
        )

    async def latest_for(self, automation_id: str) -> AutomationOccurrence | None:
        return await self.session.scalar(
            select(AutomationOccurrence)
            .where(AutomationOccurrence.automation_id == automation_id)
            .order_by(
                AutomationOccurrence.created_at.desc(), AutomationOccurrence.id.desc()
            )
            .limit(1)
        )

    async def count_statuses(
        self, automation_id: str, statuses: tuple[str, ...]
    ) -> int:
        return await self.count(
            AutomationOccurrence.automation_id == automation_id,
            AutomationOccurrence.status.in_(statuses),
        )

    async def count_dispatched_since(self, automation_id: str, since: datetime) -> int:
        return await self.count(
            AutomationOccurrence.automation_id == automation_id,
            AutomationOccurrence.dispatched_at.is_not(None),
            AutomationOccurrence.dispatched_at >= since,
        )

    async def cancel_undispatched(
        self,
        account_id: str,
        automation_id: str,
        *,
        trigger_id: str | None = None,
        error_code: str = "automation.not_active",
        now: datetime | None = None,
    ) -> int:
        """暂停/归档/停用触发器时取消尚未派发的 occurrence。"""
        criteria: list[Any] = [
            AutomationOccurrence.account_id == account_id,
            AutomationOccurrence.automation_id == automation_id,
            AutomationOccurrence.status.in_(("pending", "queued")),
        ]
        if trigger_id is not None:
            criteria.append(AutomationOccurrence.trigger_id == trigger_id)
        result = await self.session.execute(
            update(AutomationOccurrence)
            .where(*criteria)
            .values(
                status="cancelled",
                error_code=error_code,
                error_message=error_code,
                finished_at=now or datetime.now(UTC),
                queued_at=None,
            )
        )
        return int(result.rowcount or 0)

    async def list_pending_due(
        self, now: datetime, *, limit: int = 50
    ) -> list[AutomationOccurrence]:
        statement = (
            select(AutomationOccurrence)
            .where(
                AutomationOccurrence.status == "pending",
                or_(
                    AutomationOccurrence.next_attempt_at.is_(None),
                    AutomationOccurrence.next_attempt_at <= now,
                ),
            )
            .order_by(AutomationOccurrence.created_at, AutomationOccurrence.id)
            .limit(limit)
        )
        return list(await self.session.scalars(statement))

    async def list_queued(
        self, automation_id: str, limit: int = 10
    ) -> list[AutomationOccurrence]:
        statement = (
            select(AutomationOccurrence)
            .where(
                AutomationOccurrence.automation_id == automation_id,
                AutomationOccurrence.status == OCCURRENCE_QUEUED,
            )
            .order_by(
                AutomationOccurrence.queued_at,
                AutomationOccurrence.created_at,
                AutomationOccurrence.id,
            )
            .limit(limit)
        )
        return list(await self.session.scalars(statement))

    async def list_running(self, *, limit: int = 200) -> list[AutomationOccurrence]:
        statement = (
            select(AutomationOccurrence)
            .where(
                AutomationOccurrence.status == OCCURRENCE_RUNNING,
                AutomationOccurrence.run_id.is_not(None),
            )
            .order_by(AutomationOccurrence.id)
            .limit(limit)
        )
        return list(await self.session.scalars(statement))

    async def claim_pending(self, occurrence_id: str) -> bool:
        """把 pending 认领为 running(尚未写 run_id);同一事务内建 run 并回填。"""
        result = await self.session.execute(
            update(AutomationOccurrence)
            .where(
                AutomationOccurrence.id == occurrence_id,
                AutomationOccurrence.status == "pending",
            )
            .values(status=OCCURRENCE_RUNNING)
        )
        return bool(result.rowcount)

    async def promote_queued(self, occurrence_ids: list[str]) -> int:
        if not occurrence_ids:
            return 0
        result = await self.session.execute(
            update(AutomationOccurrence)
            .where(
                AutomationOccurrence.id.in_(occurrence_ids),
                AutomationOccurrence.status == OCCURRENCE_QUEUED,
            )
            .values(status="pending", queued_at=None)
        )
        return int(result.rowcount or 0)

    async def set_status_fields(
        self,
        occurrence_id: str,
        *,
        status: str,
        **values: Any,
    ) -> bool:
        result = await self.session.execute(
            update(AutomationOccurrence)
            .where(AutomationOccurrence.id == occurrence_id)
            .values(status=status, **values)
        )
        return bool(result.rowcount)

    async def purge_terminal_before(self, cutoff: datetime) -> int:
        from sqlalchemy import delete

        result = await self.session.execute(
            delete(AutomationOccurrence).where(
                AutomationOccurrence.status.in_(
                    ("succeeded", "failed", "skipped", "cancelled")
                ),
                AutomationOccurrence.created_at < cutoff,
            )
        )
        return int(result.rowcount or 0)
