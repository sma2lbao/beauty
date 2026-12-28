"""自动化仓储:automation / trigger / occurrence / 事件信封。

账号读写走 AccountRepository 作用域;调度与同步所需的跨账号扫描是系统维护
查询(同通知 sweeper / run 超时 sweeper),逐条处理时仍回到所属账号作用域。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from database.repository import AccountRepository
from sqlalchemy import and_, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from agent_orchestrator.models.automation import (
    AUTOMATION_ACTIVE,
    OCCURRENCE_QUEUED,
    OCCURRENCE_RUNNING,
    Automation,
    AutomationEvent,
    AutomationOccurrence,
    AutomationTrigger,
)


def _dialect_name(session: Any) -> str:
    bind = session.get_bind()
    return getattr(getattr(bind, "dialect", None), "name", "")


class AutomationRepository(AccountRepository[Automation]):
    model = Automation
    not_found_code = "automation.not_found"
    not_found_message = "自动化不存在"
    id_detail_key = "automation_id"

    async def list_recent(
        self,
        account_id: str,
        *,
        limit: int = 50,
        status: str | None = None,
        before: tuple[datetime, str] | None = None,
    ) -> list[Automation]:
        criteria: list[Any] = [Automation.archived_at.is_(None)]
        if status:
            criteria.append(Automation.status == status)
        if before is not None:
            created_at, automation_id = before
            criteria.append(
                or_(
                    Automation.created_at < created_at,
                    and_(
                        Automation.created_at == created_at,
                        Automation.id < automation_id,
                    ),
                )
            )
        return await self.list_scoped(
            account_id,
            *criteria,
            limit=limit,
            order_by=[Automation.created_at.desc(), Automation.id.desc()],
        )

    async def require_visible(self, account_id: str, automation_id: str) -> Automation:
        row = await self.require_for_account(account_id, automation_id)
        if row.archived_at is not None:
            raise self._not_found(automation_id)
        return row

    async def count_live_for_account(self, account_id: str) -> int:
        return await self.count(
            Automation.account_id == account_id, Automation.archived_at.is_(None)
        )

    async def list_active_for_account(self, account_id: str) -> list[Automation]:
        return await self.list_scoped(
            account_id,
            Automation.archived_at.is_(None),
            Automation.status == AUTOMATION_ACTIVE,
        )

    async def list_active(self, *, limit: int = 200) -> list[Automation]:
        """调度解锁队列用的跨账号系统查询:active 且未归档的 automation。"""
        return list(
            await self.session.scalars(
                select(Automation)
                .where(
                    Automation.status == AUTOMATION_ACTIVE,
                    Automation.archived_at.is_(None),
                )
                .order_by(Automation.id)
                .limit(limit)
            )
        )


class AutomationTriggerRepository(AccountRepository[AutomationTrigger]):
    model = AutomationTrigger
    not_found_code = "automation.trigger_not_found"
    not_found_message = "触发器不存在"
    id_detail_key = "trigger_id"

    async def list_for_automation(
        self, account_id: str, automation_id: str
    ) -> list[AutomationTrigger]:
        return await self.list_scoped(
            account_id,
            AutomationTrigger.automation_id == automation_id,
            AutomationTrigger.deleted_at.is_(None),
            order_by=[AutomationTrigger.created_at, AutomationTrigger.id],
        )

    async def list_for_automations(
        self, account_id: str, automation_ids: list[str]
    ) -> list[AutomationTrigger]:
        if not automation_ids:
            return []
        return await self.list_scoped(
            account_id,
            AutomationTrigger.automation_id.in_(automation_ids),
            AutomationTrigger.deleted_at.is_(None),
            order_by=[AutomationTrigger.created_at, AutomationTrigger.id],
        )

    async def get_for_automation(
        self, account_id: str, automation_id: str, trigger_id: str
    ) -> AutomationTrigger | None:
        return await self.session.scalar(
            self.scoped(
                account_id,
                AutomationTrigger.id == trigger_id,
                AutomationTrigger.automation_id == automation_id,
                AutomationTrigger.deleted_at.is_(None),
            )
        )

    async def require_for_automation(
        self, account_id: str, automation_id: str, trigger_id: str
    ) -> AutomationTrigger:
        row = await self.get_for_automation(account_id, automation_id, trigger_id)
        if row is None:
            raise self._not_found(trigger_id)
        return row

    async def get_by_id(self, trigger_id: str) -> AutomationTrigger | None:
        return await self.session.scalar(
            select(AutomationTrigger).where(
                AutomationTrigger.id == trigger_id,
                AutomationTrigger.deleted_at.is_(None),
            )
        )

    async def get_by_token_hash(
        self, trigger_id: str, token_hash: str
    ) -> AutomationTrigger | None:
        return await self.session.scalar(
            select(AutomationTrigger).where(
                AutomationTrigger.id == trigger_id,
                AutomationTrigger.token_hash == token_hash,
                AutomationTrigger.deleted_at.is_(None),
            )
        )

    async def list_due(
        self, now: datetime, *, limit: int = 50
    ) -> list[AutomationTrigger]:
        """到期的时间触发器(跨账号系统查询;automation 必须 active 且未归档)。"""
        statement = (
            select(AutomationTrigger)
            .join(Automation, Automation.id == AutomationTrigger.automation_id)
            .where(
                AutomationTrigger.enabled.is_(True),
                AutomationTrigger.deleted_at.is_(None),
                AutomationTrigger.next_run_at.is_not(None),
                AutomationTrigger.next_run_at <= now,
                Automation.status == AUTOMATION_ACTIVE,
                Automation.archived_at.is_(None),
            )
            .order_by(AutomationTrigger.next_run_at, AutomationTrigger.id)
            .limit(limit)
        )
        return list(await self.session.scalars(statement))

    async def list_event_triggers(
        self, account_id: str, event_type: str, *, limit: int = 200
    ) -> list[AutomationTrigger]:
        statement = (
            select(AutomationTrigger)
            .join(Automation, Automation.id == AutomationTrigger.automation_id)
            .where(
                AutomationTrigger.account_id == account_id,
                AutomationTrigger.enabled.is_(True),
                AutomationTrigger.deleted_at.is_(None),
                AutomationTrigger.kind == "event",
                AutomationTrigger.event_type == event_type,
                Automation.status == AUTOMATION_ACTIVE,
                Automation.archived_at.is_(None),
            )
            .order_by(AutomationTrigger.created_at, AutomationTrigger.id)
            .limit(limit)
        )
        return list(await self.session.scalars(statement))

    async def count_for_automation(self, automation_id: str) -> int:
        return await self.count(
            AutomationTrigger.automation_id == automation_id,
            AutomationTrigger.deleted_at.is_(None),
        )

    async def count_enabled_for_automation(self, automation_id: str) -> int:
        return await self.count(
            AutomationTrigger.automation_id == automation_id,
            AutomationTrigger.enabled.is_(True),
            AutomationTrigger.deleted_at.is_(None),
        )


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
