"""工作区域仓储:账号过滤与 404 语义在这里声明一次。"""

from __future__ import annotations

from datetime import datetime, timedelta

from database.repository import AccountRepository
from sqlalchemy import (
    Select,
    Text,
    cast,
    delete,
    desc,
    exists,
    func,
    or_,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession

from workspace_service.models.audit import SandboxAuditEvent
from workspace_service.models.git import ScopeGitRepo
from workspace_service.models.sandbox import SandboxInstance
from workspace_service.models.snapshot import WorkspaceSnapshot
from workspace_service.models.usage import SandboxUsageEvent
from workspace_service.models.workspace import Workspace, WorkspaceArtifact

#: 回收器认的"占用中"状态:creating 也可能是过期无人接管的孤儿行。
REAPABLE_STATUSES = ("running", "creating")

#: 账号配额计入的"占用中"状态:过期但未被回收的行仍占一个名额,
#: 避免"不断新建等过期"绕开配额。
OCCUPIED_STATUSES = ("running", "creating")


def _expired_statement(now: datetime, *, limit: int) -> Select[tuple[SandboxInstance]]:
    """过期沙箱候选:两类占用中状态,按到期先后;调用方决定是否加锁。"""
    return (
        select(SandboxInstance)
        .where(
            SandboxInstance.status.in_(REAPABLE_STATUSES),
            SandboxInstance.expires_at < now,
        )
        .order_by(SandboxInstance.expires_at)
        .limit(limit)
    )


def _claim_statement(
    now: datetime, *, limit: int, lock: bool
) -> Select[tuple[SandboxInstance]]:
    """领取语句:PG 追加 FOR UPDATE SKIP LOCKED,SQLite 没有行锁。

    多实例部署时,被别的副本锁住的行会被直接跳过,两个 reaper 不会领到同一批;
    SQLite 是单写者场景,靠"领取即在同事务内推后 expires_at"互斥。
    """
    statement = _expired_statement(now, limit=limit)
    if not lock:
        return statement
    return statement.with_for_update(skip_locked=True)


def _is_postgres(session: AsyncSession) -> bool:
    """领取策略按方言分叉:PG 用行锁跳过,SQLite 没有 FOR UPDATE。"""
    bind = session.get_bind()
    return getattr(getattr(bind, "dialect", None), "name", "") == "postgresql"


class WorkspaceRepository(AccountRepository[Workspace]):
    model = Workspace
    not_found_code = "workspace.not_found"
    not_found_message = "工作区不存在"
    id_detail_key = "workspace_id"


class ArtifactRepository(AccountRepository[WorkspaceArtifact]):
    model = WorkspaceArtifact
    not_found_code = "artifact.not_found"
    not_found_message = "交付物不存在"
    id_detail_key = "artifact_id"


class WorkspaceSnapshotRepository(AccountRepository[WorkspaceSnapshot]):
    model = WorkspaceSnapshot
    not_found_code = "snapshot.not_found"
    not_found_message = "工作区快照不存在"
    id_detail_key = "scope_key"

    async def find_by_scope(
        self, account_id: str, scope_key: str
    ) -> WorkspaceSnapshot | None:
        statement = self.scoped(account_id, WorkspaceSnapshot.scope_key == scope_key)
        return await self.session.scalar(statement)

    async def is_object_key_referenced(
        self,
        account_id: str,
        key: str,
        *,
        exclude_ids: tuple[str, ...] | list[str] = (),
    ) -> bool:
        """判断账号内是否仍有其它快照引用该对象键。

        bundle 按 (account_id, remote_hash, commit) 复用,可能被多个 scope 的
        快照共同引用;删除某个快照时不能直接删对象,必须排除本批快照后
        确认没有剩余引用。归档对象键按 scope 生成,同样适用(恒不共享)。
        """
        criteria = [
            or_(
                WorkspaceSnapshot.object_key == key,
                cast(WorkspaceSnapshot.repos, Text).contains(key),
            )
        ]
        if exclude_ids:
            criteria.append(WorkspaceSnapshot.id.notin_(list(exclude_ids)))
        return await self.exists_for_account(account_id, *criteria)


class CrossAccountWorkspaceSnapshotRepository:
    """后台清理专用:跨账号按保留期/孤儿条件挑选快照。

    仅用于快照 sweeper 与维护路径;HTTP 业务路径一律走
    `WorkspaceSnapshotRepository`(账号隔离)。
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def _expired_criteria(self, now: datetime, retention_days: int):
        """过期条件:按最后更新时间(保留期配置)或显式 expires_at 命中。"""
        cutoff = now - timedelta(days=retention_days)
        return or_(
            WorkspaceSnapshot.updated_at < cutoff,
            WorkspaceSnapshot.expires_at < now,
        )

    async def list_expired(
        self,
        now: datetime,
        *,
        retention_days: int,
        limit: int = 100,
    ) -> list[WorkspaceSnapshot]:
        statement = (
            select(WorkspaceSnapshot)
            .where(self._expired_criteria(now, retention_days))
            .order_by(WorkspaceSnapshot.updated_at, WorkspaceSnapshot.id)
            .limit(limit)
        )
        return list(await self.session.scalars(statement))

    async def count_expired(self, now: datetime, *, retention_days: int) -> int:
        statement = (
            select(func.count())
            .select_from(WorkspaceSnapshot)
            .where(self._expired_criteria(now, retention_days))
        )
        return int(await self.session.scalar(statement) or 0)

    def _orphan_criteria(self):
        """孤儿条件:workspace_id 非空但对应工作区已不存在。"""
        return (
            WorkspaceSnapshot.workspace_id.is_not(None),
            ~exists().where(
                Workspace.id == WorkspaceSnapshot.workspace_id,
                Workspace.account_id == WorkspaceSnapshot.account_id,
            ),
        )

    async def list_orphans(self, *, limit: int = 100) -> list[WorkspaceSnapshot]:
        statement = (
            select(WorkspaceSnapshot)
            .where(*self._orphan_criteria())
            .order_by(WorkspaceSnapshot.updated_at, WorkspaceSnapshot.id)
            .limit(limit)
        )
        return list(await self.session.scalars(statement))

    async def count_orphans(self) -> int:
        statement = (
            select(func.count())
            .select_from(WorkspaceSnapshot)
            .where(*self._orphan_criteria())
        )
        return int(await self.session.scalar(statement) or 0)

    async def delete_ids(self, ids: list[str]) -> int:
        if not ids:
            return 0
        statement = delete(WorkspaceSnapshot).where(WorkspaceSnapshot.id.in_(ids))
        result = await self.session.execute(statement)
        return int(result.rowcount or 0)


class SandboxRepository(AccountRepository[SandboxInstance]):
    model = SandboxInstance
    not_found_code = "sandbox.not_found"
    not_found_message = "沙箱不存在"
    id_detail_key = "sandbox_id"

    async def count_occupied(self, account_id: str) -> int:
        """账号下当前占用名额的沙箱数(creating/running)。"""
        total = await self.session.scalar(
            select(func.count())
            .select_from(SandboxInstance)
            .where(
                SandboxInstance.account_id == account_id,
                SandboxInstance.status.in_(OCCUPIED_STATUSES),
            )
        )
        return int(total or 0)


class SandboxAuditRepository(AccountRepository[SandboxAuditEvent]):
    """沙箱审计:append-only(只 add/list),查询按账号隔离。"""

    model = SandboxAuditEvent

    async def list_page(
        self,
        account_id: str,
        *,
        sandbox_id: str | None = None,
        action: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[SandboxAuditEvent]:
        """按创建时间倒序分页;过滤条件都可选。"""
        statement = select(SandboxAuditEvent).where(
            SandboxAuditEvent.account_id == account_id
        )
        if sandbox_id is not None:
            statement = statement.where(SandboxAuditEvent.sandbox_id == sandbox_id)
        if action is not None:
            statement = statement.where(SandboxAuditEvent.action == action)
        statement = (
            statement.order_by(
                desc(SandboxAuditEvent.created_at), desc(SandboxAuditEvent.id)
            )
            .limit(limit)
            .offset(offset)
        )
        return list(await self.session.scalars(statement))

    async def count(
        self,
        account_id: str,
        *,
        sandbox_id: str | None = None,
        action: str | None = None,
    ) -> int:
        statement = (
            select(func.count())
            .select_from(SandboxAuditEvent)
            .where(SandboxAuditEvent.account_id == account_id)
        )
        if sandbox_id is not None:
            statement = statement.where(SandboxAuditEvent.sandbox_id == sandbox_id)
        if action is not None:
            statement = statement.where(SandboxAuditEvent.action == action)
        return int(await self.session.scalar(statement) or 0)


class SandboxUsageRepository(AccountRepository[SandboxUsageEvent]):
    """沙箱生命周期计量:append-only,查询一律带账号。"""

    model = SandboxUsageEvent


class CrossAccountSandboxRepository:
    """后台/内部专用:跨账号查询过期沙箱与按 id 取策略(无"当前账号")。

    仅用于 `reap_expired` 与 `/internal/egress/check`;HTTP 业务路径一律走
    `SandboxRepository`(账号隔离)。
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, sandbox_id: str) -> SandboxInstance | None:
        """按 id 取沙箱(内部 egress 判定用;调用方已由内部密钥鉴权)。"""
        return await self.session.get(SandboxInstance, sandbox_id)

    async def list_running(self, *, limit: int = 100) -> list[SandboxInstance]:
        """后台出网事件拉取用:跨账号列出运行中的沙箱。"""
        statement = (
            select(SandboxInstance)
            .where(SandboxInstance.status == "running")
            .order_by(SandboxInstance.created_at, SandboxInstance.id)
            .limit(limit)
        )
        return list(await self.session.scalars(statement))

    async def list_expired(
        self, now: datetime, *, limit: int = 100
    ) -> list[SandboxInstance]:
        """只读地列出已过期沙箱(不领取、不推后 expires_at)。

        仅用于观察/测试;真正的回收必须走 `claim_expired`,否则多副本会重复回收。
        """
        return list(await self.session.scalars(_expired_statement(now, limit=limit)))

    async def claim_expired(
        self, now: datetime, *, limit: int = 100, lease_seconds: int = 300
    ) -> list[SandboxInstance]:
        """原子领取过期沙箱:命中行的 expires_at 在同一短事务内推后到租约末端。

        - PostgreSQL:`FOR UPDATE SKIP LOCKED`,多副本各领不同的行、互不等待;
        - SQLite:没有行锁,单写者部署下"领取即在同事务内推后 expires_at"
          已足以让下一个事务看不到这批行(写锁串行化)。

        返回领取到的行;调用方必须在**事务外**做 provider.destroy,再用短事务
        回写结果,不能在数据库事务里做外部调用。租约(默认 300s)是崩溃兜底:
        领取后进程死掉,expires_at 到点后下一轮会重新领取(因此 destroy 必须
        按幂等对待)。
        """
        statement = _claim_statement(now, limit=limit, lock=_is_postgres(self.session))
        records = list(await self.session.scalars(statement))
        if not records:
            return []
        lease_until = now + timedelta(seconds=lease_seconds)
        for record in records:
            record.expires_at = lease_until
        await self.session.flush()
        return records


class ScopeGitRepoRepository(AccountRepository[ScopeGitRepo]):
    """作用域 Git 仓库绑定:按账号隔离,按 scope_key/path 幂等。"""

    model = ScopeGitRepo
    not_found_code = "workspace.git_repo_not_found"
    not_found_message = "仓库绑定不存在"
    id_detail_key = "path"

    async def find_by_scope_path(
        self, account_id: str, scope_key: str, path: str
    ) -> ScopeGitRepo | None:
        stmt = self.scoped(
            account_id,
            ScopeGitRepo.scope_key == scope_key,
            ScopeGitRepo.path == path,
        )
        return await self.session.scalar(stmt)

    async def list_by_scope(
        self, account_id: str, scope_key: str
    ) -> list[ScopeGitRepo]:
        stmt = self.scoped(account_id, ScopeGitRepo.scope_key == scope_key)
        return list(await self.session.scalars(stmt.order_by(ScopeGitRepo.path)))
