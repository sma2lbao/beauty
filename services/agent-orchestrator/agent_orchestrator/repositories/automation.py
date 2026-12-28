"""自动化仓储:automation / trigger / occurrence / 事件信封。

账号读写走 AccountRepository 作用域;调度与同步所需的跨账号扫描是系统维护
查询(同通知 sweeper / run 超时 sweeper),逐条处理时仍回到所属账号作用域。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from database.repository import AccountRepository
from sqlalchemy import and_, or_, select

from agent_orchestrator.models.automation import (
    AUTOMATION_ACTIVE,
    Automation,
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
