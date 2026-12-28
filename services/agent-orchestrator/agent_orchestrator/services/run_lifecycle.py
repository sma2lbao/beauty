"""run 生命周期与状态机:创建/列表/指令队列/多轮上下文/状态守卫。

状态迁移表 TRANSITIONS 是唯一事实来源:各对外动作只声明动作名,
非法迁移统一 ConflictError(409),错误码与文案与旧版一致。
"""

from __future__ import annotations

from datetime import UTC, datetime

from common.errors import ConflictError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_orchestrator.models.runs import PendingInstruction, Run
from agent_orchestrator.repositories import (
    ConversationRepository,
    InstructionRepository,
    MessageRepository,
    RunRepository,
)
from agent_orchestrator.schemas.runs import RunCreate, RunStatus
from agent_orchestrator.services import compaction, history, pagination
from agent_orchestrator.services.compaction import CompactionResult
from agent_orchestrator.services.llm_binding import model_for_conversation
from agent_orchestrator.services.run_events import append_event
from agent_orchestrator.services.run_quota import _enforce_quota
from agent_orchestrator.services.skill_packages import SkillDefinition

#: 动作 → 允许的源状态(状态迁移表)。
TRANSITIONS: dict[str, frozenset[RunStatus]] = {
    "plan": frozenset({RunStatus.PENDING}),
    "update_plan": frozenset({RunStatus.AWAITING_APPROVAL}),
    "approve": frozenset({RunStatus.AWAITING_APPROVAL}),
    "confirm": frozenset({RunStatus.AWAITING_CONFIRMATION}),
    "reject": frozenset({RunStatus.AWAITING_APPROVAL}),
    "retry": frozenset({RunStatus.FAILED}),
    "resume": frozenset({RunStatus.BLOCKED}),
    # 交互提问回答(tool-service §10.2):只有挂起提问时能回答;answer API 专用。
    "answer": frozenset({RunStatus.AWAITING_INPUT}),
    # 回退重跑(P1-C,见 docs/contracts/recovery.md §6):终态(完成/失败/取消/阻塞)
    # 可回到指定 checkpoint 重跑该点之后的部分;attempts 不变(不是重试,是同线程续跑)。
    "rewind": frozenset(
        {
            RunStatus.COMPLETED,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
            RunStatus.BLOCKED,
        }
    ),
    # 崩溃续跑(内部动作,不作为 API 暴露,见 docs/contracts/recovery.md §8):执行中
    # 的 run 由图 checkpoint 续跑;不可续时退化为新 attempt 的重新规划。
    "recover": frozenset({RunStatus.PLANNING, RunStatus.RUNNING}),
    # 异步子代理唤醒(L2,docs/contracts/subagents.md):父 run 停在 awaiting_subagent
    # 时由 subagent job 恢复图;子代理未全部终态时动作只做一次检查后收手。
    "subagent": frozenset({RunStatus.AWAITING_SUBAGENT}),
    # 取消(P0-2/S6):非终态都可取消。running/planning 是协作式——节点边界与
    # 执行期外呼都会让路(见 graph/cancellation.py);已发到沙箱的命令不打断,
    # 执行边界回来读库发现 cancelled 后跳过终态覆盖(见 _apply_graph_result)。
    "cancel": frozenset(
        {
            RunStatus.PENDING,
            RunStatus.PLANNING,
            RunStatus.RUNNING,
            RunStatus.AWAITING_APPROVAL,
            RunStatus.AWAITING_CONFIRMATION,
            RunStatus.AWAITING_INPUT,
            RunStatus.AWAITING_SUBAGENT,
            RunStatus.BLOCKED,
        }
    ),
}


async def require_run(session: AsyncSession, account_id: str, run_id: str) -> Run:
    """取账号内 run;不存在 → NotFoundError(404)。"""
    return await RunRepository(session).require_for_account(account_id, run_id)


def _require_status(run: Run, *allowed: RunStatus) -> None:
    if run.status not in {status.value for status in allowed}:
        raise ConflictError(
            "run.invalid_state",
            f"run 状态 {run.status} 不允许该操作",
            details={"run_id": run.id, "status": run.status},
        )


def require_transition(run: Run, action: str) -> None:
    """状态机守卫:按迁移表校验当前状态是否允许该动作(非法迁移 → 409)。"""
    _require_status(run, *TRANSITIONS[action])


def mark_started(run: Run, now: datetime | None = None) -> None:
    """首次进入执行态时落 started_at(P1-C):超时基准,只写一次。

    resume/确认续跑不重置时钟——否则用户隔一天点「继续」就白送一整个超时窗口。
    """
    if run.started_at is None:
        run.started_at = now or datetime.now(UTC)


async def create_run(
    session: AsyncSession,
    account_id: str,
    data: RunCreate,
    *,
    skill: SkillDefinition | None = None,
    compaction: CompactionResult | None = None,
) -> Run:
    """建 run;skill 定义(内置或上传包)在此**冻结**为快照列。

    上传包额外冻结 version_id/object_key/sha256 与执行字段——之后用户上传
    新版本不影响本 run(P3-C 的 skill_run 按 run 上的快照取包执行)。
    工作区归属:显式给的就用,否则从所属对话继承(对话在哪个工作区,run 就在哪)。
    配额(P0-2):建 run 前先过准入闸,超限直接 429,不留下半残 run。
    compaction 非空表示建 run 前刚压缩过对话历史:摘要已落库(执行图据此
    只读摘要),这里补一条 run.compacted.v1 事件,让事件流/前端能看到
    "这轮上下文被折叠过"——压缩必须可观测,否则排查上下文丢失时没有依据。
    """
    await _enforce_quota(session, account_id)
    manifest = skill.manifest if skill else None
    workspace_id = data.workspace_id
    # P1-G 模型快照:显式指定优先,否则继承所属会话的模型偏好;
    # 二者都为空即"未指定"(执行走网关默认路由)。
    model = data.model
    repo_ref = data.repo_ref.model_dump() if data.repo_ref else None
    if data.conversation_id and (
        workspace_id is None or model is None or repo_ref is None
    ):
        conversation = await ConversationRepository(session).get_for_account(
            account_id, data.conversation_id
        )
        if conversation is not None:
            if workspace_id is None:
                workspace_id = conversation.workspace_id
            if model is None:
                model = model_for_conversation(conversation)
            if repo_ref is None:
                repo_ref = conversation.repo_ref
    run = Run(
        account_id=account_id,
        title=data.title,
        goal=data.goal,
        status=RunStatus.PENDING.value,
        acceptance_criteria=data.acceptance_criteria,
        expected_deliverables=[],
        conversation_id=data.conversation_id,
        workspace_id=workspace_id,
        repo_ref=repo_ref,
        skill_id=manifest.id if manifest else data.skill_id,
        skill_system_prompt=manifest.system_prompt if manifest else None,
        # None=技能未声明工具白名单(不限制);[] 是显式"不用工具",原样冻结。
        skill_tools=(
            list(manifest.tools) if manifest and manifest.tools is not None else None
        ),
        skill_version_id=skill.version_id if skill else None,
        skill_object_key=skill.object_key if skill else None,
        skill_sha256=skill.sha256 if skill else None,
        skill_entrypoint=list(skill.entrypoint) if skill and skill.entrypoint else None,
        skill_runtime=skill.runtime if skill else None,
        skill_network=skill.network if skill else None,
        skill_timeout_seconds=skill.timeout_seconds if skill else None,
        mcp_server_ids=list(data.mcp_server_ids or []),
        connector_providers=list(data.connector_providers or []),
        model=model,
        timeout_seconds=data.timeout_seconds,
        priority=data.priority,
        token_budget=data.token_budget,
        cost_budget_usd=data.cost_budget_usd,
        auto_approve_plan=data.auto_approve_plan,
    )
    await RunRepository(session).add(run)
    await append_event(
        session,
        run,
        "run.created.v1",
        {"title": run.title, "skill_id": run.skill_id},
    )
    if compaction is not None:
        # 纯展示类事件(同 token.delta.v1/run.step.v1):只进 run 事件流供排查,
        # 不进 outbox——HTTP 路径挂了 recorder 而 job worker 路径没挂,进 outbox
        # 会让同一事件在两条路径上投递行为不一致;将来要跨服务消费再打开。
        await append_event(
            session,
            run,
            "run.compacted.v1",
            {
                "summary_chars": len(compaction.summary),
                "covered_messages": compaction.covered_messages,
                "tokens_before": compaction.tokens_before,
                "tokens_after": compaction.tokens_after,
            },
            record_outbox=False,
        )
    return run


async def list_runs(
    session: AsyncSession,
    account_id: str,
    limit: int = 50,
    *,
    q: str | None = None,
    cursor: str | None = None,
) -> tuple[list[Run], str | None]:
    """账号内 run 列表:最新在前(控制台首页用);id 兜底保证顺序确定。

    keyset 分页:多取一条判断 has_more,用最后一条 id 作下一页游标;
    q 按标题/目标模糊搜索。
    """
    before_id = (
        pagination.decode_cursor(
            cursor, error_code="run.bad_cursor", message="分页游标无效"
        )
        if cursor
        else None
    )
    rows = await RunRepository(session).list_recent(
        account_id, limit + 1, q=q, before_id=before_id
    )
    has_more = len(rows) > limit
    items = rows[:limit]
    next_cursor = pagination.encode_cursor(items[-1].id) if has_more and items else None
    return items, next_cursor


async def queue_instruction(
    session: AsyncSession, account_id: str, run_id: str, content: str
) -> PendingInstruction:
    """追加指令(§6.5):排队等下一个图边界消费;终态 run 拒绝。"""
    run = await require_run(session, account_id, run_id)
    if run.status in (
        RunStatus.COMPLETED.value,
        RunStatus.FAILED.value,
        RunStatus.CANCELLED.value,
    ):
        raise ConflictError(
            "run.invalid_state",
            f"run 已 {run.status},不能再追加指令",
            details={"run_id": run.id, "status": run.status},
        )
    instruction = PendingInstruction(
        account_id=account_id, run_id=run.id, content=content, status="queued"
    )
    await InstructionRepository(session).add(instruction)
    await append_event(
        session,
        run,
        "run.instruction.queued.v1",
        {"instruction_id": instruction.id, "chars": len(content)},
    )
    return instruction


async def list_instructions(
    session: AsyncSession, account_id: str, run_id: str
) -> list[PendingInstruction]:
    """该 run 的指令队列(queued/consumed 都返回,控制台据此展示)。"""
    await require_run(session, account_id, run_id)  # 404 校验 + 账号隔离
    return await InstructionRepository(session).list_for_run(account_id, run_id)


async def _consume_instructions(session: AsyncSession, run: Run) -> list[str]:
    """消费排队指令(§6.5):标记 consumed + 落事件,返回内容供并入图状态。"""
    queued = await InstructionRepository(session).list_queued(run.account_id, run.id)
    contents: list[str] = []
    for instruction in queued:
        instruction.status = "consumed"
        contents.append(instruction.content)
        await append_event(
            session,
            run,
            "run.instruction.consumed.v1",
            {"instruction_id": instruction.id, "chars": len(instruction.content)},
        )
    if contents:
        await session.flush()
    return contents


async def _conversation_history(
    session: AsyncSession, run: Run
) -> list[dict[str, str]]:
    """对话多轮上下文:run 建立之前的消息(排除本 run 自己的消息)。

    排除口径见 MessageRepository.list_history——触发本 run 的用户消息
    (先落库再建 run)与并发到达的追加指令都不会重复进上下文;
    截断口径(条数/单条字数)与直接对话共用 services.history。

    已压缩的消息不再重复带入:摘要覆盖点之前的原文由摘要块代表,只回放
    覆盖点之后的原文(压缩在发消息/建 run 之前完成,执行图这里不调模型)。
    """
    summary, covered_until = await compaction.summary_for(
        session, run.account_id, run.conversation_id
    )
    rows = await MessageRepository(session).list_history(
        run.account_id,
        run.conversation_id,
        before=run.created_at,
        exclude_run_id=run.id,
    )
    return history.to_prompt(history.filter_after(rows, covered_until), summary=summary)


MAX_TITLE = 200
RETRY_SUFFIX = "(重试)"


def _retry_title(title: str) -> str:
    """派生 run 的标题:带 (重试) 标记便于在列表里区分,并守住列宽。"""
    return f"{title}{RETRY_SUFFIX}"[:MAX_TITLE]
