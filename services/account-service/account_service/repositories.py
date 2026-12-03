"""账号域仓储:账号过滤与 404 语义在这里声明一次,业务层不再手写。

- `UserRepository` 用无账号语义的 `Repository`(users 自身即账号主体);
- 其余账号私有表用 `AccountRepository`(读取自动带 account_id,跨账号 404);
- 少数"登录入口没有账号上下文"的读(按 email / 外部身份 / token 哈希)以显式
  命名方法留在各自仓储,用 `select` 逃生口,方法名声明这个例外。
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal

from database.repository import AccountRepository, Repository
from sqlalchemy import case, func, select, update
from sqlalchemy.sql.elements import ColumnElement

from account_service.models.account import (
    ApiKey,
    AuditLog,
    BYOKKey,
    OAuthAuthorizationCode,
    OAuthClient,
    OAuthIdentity,
    OAuthToken,
    RefreshToken,
    Session,
    UsageEvent,
    User,
)


class UserRepository(Repository[User]):
    model = User
    not_found_code = "account.account_not_found"
    not_found_message = "账号不存在"
    id_detail_key = "account_id"

    async def find_active_by_email(self, email: str) -> User | None:
        """按 email 找可登录账号(登录入口的协议例外,见模块说明)。"""
        statement = (
            select(User)
            .where(User.email == email, User.status == "active")
            .order_by(User.created_at, User.id)
            .limit(1)
        )
        return await self.session.scalar(statement)

    async def find_by_email(self, email: str) -> User | None:
        """按 email 找账号(注册查重用;大小写已由调用方归一)。"""
        return await self.session.scalar(
            select(User).where(User.email == email).limit(1)
        )

    async def search(
        self, *criteria: ColumnElement[bool], limit: int, offset: int = 0
    ) -> list[User]:
        """管理面账号检索(唯一跨账号读):created_at desc, id desc 稳定分页。"""
        statement = (
            select(User)
            .where(*criteria)
            .order_by(User.created_at.desc(), User.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(await self.session.scalars(statement))

    async def emails_for(self, account_ids: Sequence[str]) -> dict[str, str]:
        """管理面成本看板的 top 账号 email:跨账号批量读(查不到的不返回)。"""
        ids = list(account_ids)
        if not ids:
            return {}
        rows = await self.session.execute(
            select(User.id, User.email).where(User.id.in_(ids))
        )
        return {row[0]: row[1] for row in rows}


class SessionRepository(AccountRepository[Session]):
    model = Session
    not_found_code = "account.session_not_found"
    not_found_message = "会话不存在"
    id_detail_key = "session_id"

    async def revoke_all_for_account(self, account_id: str) -> int:
        """停用账号时批量吊销其全部活跃会话,返回吊销行数。"""
        result = await self.session.execute(
            update(Session)
            .where(Session.account_id == account_id, Session.status == "active")
            .values(status="revoked")
        )
        return int(result.rowcount or 0)


class OAuthIdentityRepository(AccountRepository[OAuthIdentity]):
    model = OAuthIdentity
    not_found_code = "account.oauth_identity_not_found"
    not_found_message = "社交登录身份不存在"
    id_detail_key = "oauth_identity_id"

    async def find_by_provider_subject(
        self, provider: str, subject: str
    ) -> OAuthIdentity | None:
        """登录入口无账号上下文:provider + subject 是外部身份的唯一键。"""
        return await self.session.scalar(
            self.select(
                OAuthIdentity.provider == provider,
                OAuthIdentity.subject == subject,
            )
        )


class OAuthClientRepository(Repository[OAuthClient]):
    """OAuth 客户端是全局表(授权时才绑定账号);按 client_id 查。"""

    model = OAuthClient
    not_found_code = "oauth.client_not_found"
    not_found_message = "OAuth 客户端不存在"
    id_detail_key = "client_id"

    async def find(self, client_id: str) -> OAuthClient | None:
        return await self.session.scalar(
            select(OAuthClient).where(OAuthClient.client_id == client_id)
        )


class OAuthCodeRepository(AccountRepository[OAuthAuthorizationCode]):
    model = OAuthAuthorizationCode
    not_found_code = "oauth.code_not_found"
    not_found_message = "授权码不存在"
    id_detail_key = "code"

    async def find_by_hash(self, code_hash: str) -> OAuthAuthorizationCode | None:
        return await self.session.scalar(
            self.select(OAuthAuthorizationCode.code_hash == code_hash)
        )


class OAuthTokenRepository(AccountRepository[OAuthToken]):
    model = OAuthToken
    not_found_code = "oauth.token_not_found"
    not_found_message = "OAuth token 不存在"
    id_detail_key = "token"

    async def find_by_access_hash(self, token_hash: str) -> OAuthToken | None:
        return await self.session.scalar(
            self.select(OAuthToken.access_hash == token_hash)
        )

    async def find_by_refresh_hash(self, token_hash: str) -> OAuthToken | None:
        return await self.session.scalar(
            self.select(OAuthToken.refresh_hash == token_hash)
        )

    async def list_active_for_account(self, account_id: str) -> list[OAuthToken]:
        return await self.list_scoped(account_id, OAuthToken.revoked_at.is_(None))


class ApiKeyRepository(AccountRepository[ApiKey]):
    model = ApiKey
    not_found_code = "api_key.not_found"
    not_found_message = "API Key 不存在"
    id_detail_key = "api_key_id"

    async def find_by_hash(self, key_hash: str) -> ApiKey | None:
        return await self.session.scalar(self.select(ApiKey.key_hash == key_hash))


class UsageEventRepository(AccountRepository[UsageEvent]):
    model = UsageEvent
    not_found_code = "usage.event_not_found"
    not_found_message = "用量事件不存在"
    id_detail_key = "usage_event_id"

    async def find_by_event_id(
        self, account_id: str, event_id: str
    ) -> UsageEvent | None:
        """投递幂等:同一账号下按 event_id 取已落库的用量事件。"""
        return await self.session.scalar(
            self.scoped(account_id, UsageEvent.event_id == event_id)
        )

    async def list_since(self, account_id: str, since) -> list[UsageEvent]:
        return await self.list_scoped(
            account_id,
            UsageEvent.created_at >= since,
            order_by=[UsageEvent.created_at],
        )


class AuditLogRepository(Repository[AuditLog]):
    """审计日志仓储:append-only,只暴露 add/list/count(没有 update/delete)。

    跨账号读是管理面自身的职责(审计查看不看 actor 的账号归属)。
    """

    model = AuditLog
    not_found_code = "audit.log_not_found"
    not_found_message = "审计记录不存在"
    id_detail_key = "audit_log_id"

    async def list_page(
        self, *criteria: ColumnElement[bool], limit: int, offset: int = 0
    ) -> list[AuditLog]:
        """created_at desc, id desc:同秒批量写入也能稳定翻页。"""
        statement = (
            select(AuditLog)
            .where(*criteria)
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(await self.session.scalars(statement))


class AdminUsageRepository(Repository[UsageEvent]):
    """管理面跨账号用量聚合(admin-plane §3.2):管理端唯一跨账号读。

    单条 group by 覆盖一页账号,避免按账号 N+1;其余用量读仍走
    UsageEventRepository 的账号隔离方法。
    """

    model = UsageEvent

    async def month_totals(
        self, account_ids: Sequence[str], since: datetime
    ) -> dict[str, tuple[int, int, Decimal, int]]:
        """按账号聚合 [since, now) 的 tokens/事件数/金额/未计价条数。"""
        ids = list(account_ids)
        if not ids:
            return {}
        statement = (
            select(
                UsageEvent.account_id,
                func.coalesce(func.sum(UsageEvent.total_tokens), 0),
                func.count(UsageEvent.id),
                func.coalesce(func.sum(UsageEvent.cost_usd), 0),
                func.coalesce(
                    func.sum(case((UsageEvent.cost_usd.is_(None), 1), else_=0)), 0
                ),
            )
            .where(UsageEvent.account_id.in_(ids), UsageEvent.created_at >= since)
            .group_by(UsageEvent.account_id)
        )
        rows = await self.session.execute(statement)
        return {row[0]: (int(row[1]), int(row[2]), row[3], int(row[4])) for row in rows}

    async def cost_totals(
        self, since: datetime
    ) -> tuple[int, int, Decimal, int, int, int]:
        """[since, now) 的平台总量:(事件, tokens, 成本, 未计价, platform, byok)。

        未计价事件按 0 计入金额、单独计数(与 insights.usage_summary 同口径)。
        """
        statement = select(
            func.count(UsageEvent.id),
            func.coalesce(func.sum(UsageEvent.total_tokens), 0),
            func.coalesce(func.sum(UsageEvent.cost_usd), 0),
            func.coalesce(
                func.sum(case((UsageEvent.cost_usd.is_(None), 1), else_=0)), 0
            ),
            func.coalesce(
                func.sum(case((UsageEvent.billing_source == "platform", 1), else_=0)),
                0,
            ),
            func.coalesce(
                func.sum(case((UsageEvent.billing_source == "byok", 1), else_=0)), 0
            ),
        ).where(UsageEvent.created_at >= since)
        row = (await self.session.execute(statement)).one()
        return (
            int(row[0]),
            int(row[1]),
            row[2],
            int(row[3]),
            int(row[4]),
            int(row[5]),
        )

    async def cost_by_day(
        self, since: datetime
    ) -> list[tuple[str, int, int, Decimal, int]]:
        """按 UTC 自然日聚合:(date 'YYYY-MM-DD', 事件, tokens, 成本, 未计价)。

        sqlite 的 func.date 返回字符串、Postgres 返回 date,统一 str()[:10]。
        """
        day = func.date(UsageEvent.created_at)
        statement = (
            select(
                day,
                func.count(UsageEvent.id),
                func.coalesce(func.sum(UsageEvent.total_tokens), 0),
                func.coalesce(func.sum(UsageEvent.cost_usd), 0),
                func.coalesce(
                    func.sum(case((UsageEvent.cost_usd.is_(None), 1), else_=0)), 0
                ),
            )
            .where(UsageEvent.created_at >= since)
            .group_by(day)
        )
        rows = await self.session.execute(statement)
        return [
            (str(row[0])[:10], int(row[1]), int(row[2]), row[3], int(row[4]))
            for row in rows
        ]

    async def cost_by_model(
        self, since: datetime
    ) -> list[tuple[str, int, int, Decimal, int]]:
        """按模型聚合:(model, 事件, tokens, 成本, 未计价);topN 由服务层切。"""
        statement = (
            select(
                UsageEvent.model,
                func.count(UsageEvent.id),
                func.coalesce(func.sum(UsageEvent.total_tokens), 0),
                func.coalesce(func.sum(UsageEvent.cost_usd), 0),
                func.coalesce(
                    func.sum(case((UsageEvent.cost_usd.is_(None), 1), else_=0)), 0
                ),
            )
            .where(UsageEvent.created_at >= since)
            .group_by(UsageEvent.model)
        )
        rows = await self.session.execute(statement)
        return [
            (str(row[0]), int(row[1]), int(row[2]), row[3], int(row[4])) for row in rows
        ]

    async def cost_by_source(self, since: datetime) -> list[tuple[str, int, Decimal]]:
        """按计费来源聚合:(billing_source, 事件, 成本)。"""
        statement = (
            select(
                UsageEvent.billing_source,
                func.count(UsageEvent.id),
                func.coalesce(func.sum(UsageEvent.cost_usd), 0),
            )
            .where(UsageEvent.created_at >= since)
            .group_by(UsageEvent.billing_source)
        )
        rows = await self.session.execute(statement)
        return [(str(row[0]), int(row[1]), row[2]) for row in rows]

    async def cost_by_account(
        self, since: datetime
    ) -> list[tuple[str, int, int, Decimal]]:
        """按账号聚合:(account_id, 事件, tokens, 成本);topN 由服务层切。"""
        statement = (
            select(
                UsageEvent.account_id,
                func.count(UsageEvent.id),
                func.coalesce(func.sum(UsageEvent.total_tokens), 0),
                func.coalesce(func.sum(UsageEvent.cost_usd), 0),
            )
            .where(UsageEvent.created_at >= since)
            .group_by(UsageEvent.account_id)
        )
        rows = await self.session.execute(statement)
        return [(str(row[0]), int(row[1]), int(row[2]), row[3]) for row in rows]


class BYOKRepository(AccountRepository[BYOKKey]):
    model = BYOKKey
    not_found_code = "byok.not_found"
    not_found_message = "BYOK 密钥不存在"
    id_detail_key = "provider"

    async def find_for_provider(self, account_id: str, provider: str) -> BYOKKey | None:
        return await self.session.scalar(
            self.scoped(account_id, BYOKKey.provider == provider)
        )


class RefreshTokenRepository(AccountRepository[RefreshToken]):
    model = RefreshToken
    not_found_code = "account.refresh_not_found"
    not_found_message = "刷新令牌不存在"
    id_detail_key = "refresh_token_id"

    async def find_by_hash(self, token_hash: str) -> RefreshToken | None:
        """按哈希取令牌(刷新入口无账号上下文,哈希即 256 位随机凭据)。"""
        return await self.session.scalar(
            self.select(RefreshToken.token_hash == token_hash)
        )

    async def revoke_all_for_account(
        self, account_id: str, *, revoked_at: datetime
    ) -> int:
        """停用账号时批量吊销其全部未吊销刷新令牌,返回吊销行数。"""
        result = await self.session.execute(
            update(RefreshToken)
            .where(
                RefreshToken.account_id == account_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=revoked_at)
        )
        return int(result.rowcount or 0)
