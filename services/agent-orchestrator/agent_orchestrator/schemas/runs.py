"""对外 DTO(pydantic)。与 ORM 模型分离:传输契约不泄漏存储细节。"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from agent_orchestrator.schemas.repo import RepoRef


class RunStatus(StrEnum):
    """run 状态机(架构 §6.2):goal 语义,blocked 可 resume。"""

    PENDING = "pending"
    PLANNING = "planning"
    AWAITING_APPROVAL = "awaiting_approval"
    RUNNING = "running"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    # 交互提问(docs/contracts/tool-service.md §6.2):模型已提问、run 停在 ask_gate
    # 等用户回答;只能 answer(取消亦可),DB 列 String(32) 无需迁移。
    AWAITING_INPUT = "awaiting_input"
    # 异步子代理(L2):父 run 已把子代理排进队列并挂起,子 run 到终态后
    # 由 subagent job 唤醒;可取消,DB 列 String(32) 无需迁移。
    AWAITING_SUBAGENT = "awaiting_subagent"
    BLOCKED = "blocked"
    # 取消(P0-2):任意非终态都可取消;执行中的图调用不强制打断,
    # 执行边界回来时读到 cancelled 就不再覆盖终态(协作式取消)。
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    FAILED = "failed"


class RunCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    goal: str = Field(min_length=1)
    acceptance_criteria: list[str] = Field(default_factory=list)
    # 对话归属:由对话消息触发的 run 带;控制台直建为空
    conversation_id: str | None = Field(default=None, min_length=1, max_length=32)
    # 工作区归属:不传则从所属对话继承(直建 run 为空)
    workspace_id: str | None = Field(default=None, min_length=1, max_length=32)
    repo_ref: RepoRef | None = None
    # 可选 Skill(M1):创建时快照 manifest,plan/execute 注入约束与工具白名单
    skill_id: str | None = Field(default=None, max_length=80)
    # 显式引用的 MCP server:非空时只装配这些 server 的工具(空 = 全部已启用)
    mcp_server_ids: list[str] = Field(default_factory=list, max_length=10)
    # 显式引用的连接器 provider(P1):非空时只装配这些 provider 的工具
    connector_providers: list[str] = Field(default_factory=list, max_length=10)
    # 模型路由(P1-G):不传则从所属对话继承,再没有就走网关默认路由
    model: str | None = Field(default=None, min_length=1, max_length=120)
    # 执行超时(P1-C):不传 = 用全局 settings 默认;0 表示本 run 关闭超时。
    # 上限 7 天,避免一次误填把 run 永久钉住。
    timeout_seconds: int | None = Field(default=None, ge=0, le=604800)
    # 调度优先级(P1-C):数字越大越先执行,默认 0,允许负数压低。
    priority: int = Field(default=0, ge=-100, le=100)
    # 自动化每次触发的预算快照(可空):空表示走全局默认/不额外限制。
    token_budget: int | None = Field(default=None, ge=1000, le=10_000_000)
    cost_budget_usd: float | None = Field(default=None, gt=0, le=1_000_000)
    auto_approve_plan: bool = False


class ExpectedDeliverableRead(BaseModel):
    """计划声明的预期交付物(plan 解析结果,驱动执行与验收)。"""

    filename: str | None = None
    kind: str = "file"
    description: str = ""
    required: bool = True


class RunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    goal: str
    status: RunStatus
    rounds: int
    attempts: int
    acceptance_criteria: list[str]
    expected_deliverables: list[ExpectedDeliverableRead] = Field(default_factory=list)
    verification: dict[str, Any] | None = None
    status_reason: str | None
    parent_run_id: str | None = None
    # 子 run 血缘(P1-E):"retry" / "subagent" / 空(顶层);agent_name 仅子代理有
    parent_kind: str | None = None
    agent_name: str | None = None
    conversation_id: str | None = None
    workspace_id: str | None = None
    repo_ref: dict[str, Any] | None = None
    skill_id: str | None = None
    mcp_server_ids: list[str] = Field(default_factory=list)
    connector_providers: list[str] = Field(default_factory=list)
    # 模型路由快照(P1-G):为空表示建 run 时未指定(执行走网关默认)
    model: str | None = None
    # 最近一次执行的 trace_id(观测深链);未执行过或 tracing 未启用为空
    trace_id: str | None = None
    # 执行超时/优先级/首次开始时刻(P1-C):超时与优先级见 RunCreate;
    # started_at 为空表示尚未进入 planning/running(超时基准回退 created_at)。
    timeout_seconds: int | None = None
    priority: int = 0
    started_at: datetime | None = None
    source_automation_id: str | None = None
    source_occurrence_id: str | None = None
    token_budget: int | None = None
    cost_budget_usd: float | None = None
    auto_approve_plan: bool = False
    created_at: datetime


class RunPage(BaseModel):
    """run 列表分页:keyset 游标(created_at + id),避免 offset 漂移。"""

    items: list[RunRead]
    next_cursor: str | None = None


class CheckpointSummary(BaseModel):
    """checkpoint 的状态摘要(列表页只给够判断的量级,不回传整份状态)。"""

    rounds: int = 0
    plan_chars: int = 0
    tool_calls: int = 0
    todos_count: int = 0
    artifact_ready: bool = False


class CheckpointRead(BaseModel):
    """run 的一个 graph checkpoint(P1-C,见 docs/contracts/recovery.md §5)。

    checkpoint_id 是回退/分叉的寻址键;created_at 取 checkpoint 时间戳,缺失时
    回退 run.updated_at;runnable=True 表示该点之后还有节点待跑。
    """

    checkpoint_id: str
    step: int | None = None
    source: str | None = None
    next: list[str] = Field(default_factory=list)
    created_at: datetime | None = None
    parent_checkpoint_id: str | None = None
    runnable: bool = False
    summary: CheckpointSummary = Field(default_factory=CheckpointSummary)


class RewindRequest(BaseModel):
    """回退重跑(P1-C §6):从指定 checkpoint 起复用同一线程继续执行。"""

    checkpoint_id: str = Field(min_length=1, max_length=128)
    reason: str | None = Field(default=None, max_length=2000)
    #: S5:该 run 已发生写操作时必须显式确认(外部副作用不会被回滚)
    acknowledge_side_effects: bool = Field(default=False)


class ForkRequest(BaseModel):
    """分叉(P1-C §7):新起一条 run 线程,可选择性种入父 checkpoint 的状态。"""

    checkpoint_id: str | None = Field(default=None, min_length=1, max_length=128)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    #: S5:带 checkpoint 种入(=会重放父 run 节点)时,父 run 有写操作必须确认
    acknowledge_side_effects: bool = Field(default=False)


class SideEffectRead(BaseModel):
    """一次已发起的外部写(rewind/fork 前的台账,S5)。"""

    model_config = ConfigDict(from_attributes=True)

    seq: int
    tool_call_id: str | None = None
    name: str
    risk: str
    decision: str
    ok: bool
    arguments: str


class RunEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    run_id: str
    seq: int
    type: str
    payload: dict[str, Any]
    occurred_at: str


class StepRead(BaseModel):
    """run 步骤视图(S1):run.step.v1 的事件投影,不是表(07-run-step-model.md)。

    node/phase 是步骤归属的节点与阶段;round 是该 (attempt, node) 的第几次执行;
    started_at/finished_at/duration_ms 给出可定位的时间线。
    """

    seq: int
    step_id: str
    node: str
    phase: str
    attempt: int
    round: int
    status: str
    started_at: datetime
    finished_at: datetime | None = None
    duration_ms: int | None = None


#: 过程项分类(事件分类学 §4):plan 一等项 + 工具执行细分的五类 + 子代理委派。
RunItemKind = Literal[
    "plan", "tool", "file_change", "mcp_call", "search", "todo", "subagent"
]

#: 过程项相位(§5):started/delta/completed/failed;delta 当前预留。
RunItemPhase = Literal["started", "delta", "completed", "failed"]


class RunItemRead(BaseModel):
    """run 过程项视图(P1-D):run.item.v1 按 item_id 合并后的投影,不是表。

    同项多相位按 ``item_id`` 合并成一条:phase/status/finished_at/duration_ms
    取最新相位,data 按 key 浅合并;seq 与静态字段取首条事件(排序锚点)。
    """

    item_id: str
    thread_id: str
    turn_id: str
    kind: RunItemKind
    phase: RunItemPhase
    status: str
    node: str | None = None
    step_id: str | None = None
    attempt: int
    title: str
    seq: int
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_ms: int | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class TodoItem(BaseModel):
    """任务清单项(M4):位置即顺序,status 是模型自己维护的三态。"""

    content: str
    status: Literal["pending", "in_progress", "completed"]


class TodoCounts(BaseModel):
    pending: int = 0
    in_progress: int = 0
    completed: int = 0


class TodoRead(BaseModel):
    """任务清单视图(M4):runs.todos 快照 + 最近一次变更的 revision。

    revision 来自 run.todo.updated.v1 的最新事件,前端用它判断"清单变过没有";
    快照列本身不带版本号。
    """

    run_id: str
    todos: list[TodoItem] = Field(default_factory=list)
    counts: TodoCounts = Field(default_factory=TodoCounts)
    revision: int = 0


class PlanUpdate(BaseModel):
    """审批前编辑计划(§6.1:plan 是可编辑工件)。"""

    plan_markdown: str = Field(min_length=1, max_length=20000)


class RejectRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


class ConfirmRequest(BaseModel):
    """写操作确认(§6.2):放行则执行,拒绝则跳过并继续验收。

    `grant` 是确认时的授权范围(P1-A):once 只放行本次;session 在本会话内
    自动放行本次确认闸里的工具(无会话时降级 once);always 写账号级 auto 策略。
    reject 忽略 grant。
    """

    action: Literal["approve", "reject"]
    reason: str | None = Field(default=None, max_length=2000)
    grant: Literal["once", "session", "always"] = "once"


class AnswerItem(BaseModel):
    """单个问题的回答:index 对应 questions 下标(§10.5)。"""

    index: int = Field(ge=0, le=3)
    labels: list[str] = Field(default_factory=list, max_length=4)
    custom: str | None = Field(default=None, max_length=1000)


class RunAnswerRequest(BaseModel):
    """回答 ask_question 提问(§10.5):decline 时 answers 可空。"""

    question_id: str = Field(min_length=1, max_length=64)
    action: Literal["answer", "decline"] = "answer"
    answers: list[AnswerItem] = Field(default_factory=list, max_length=4)


class RunAnswerRead(BaseModel):
    """answer API 的 202 响应:接受后返回 run 快照(幂等成功也回 202)。"""

    run: RunRead
    accepted: bool = True


class CancelRequest(BaseModel):
    """取消 run(P0-2):reason 可选,落 run.cancelled.v1 与 status_reason。"""

    reason: str | None = Field(default=None, max_length=2000)


class InstructionCreate(BaseModel):
    """运行中追加指令(§6.5):在下一个图边界(规划/放行/确认)被消费。"""

    content: str = Field(min_length=1, max_length=2000)


class InstructionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    run_id: str
    content: str
    status: str
    created_at: datetime


class PlanRead(BaseModel):
    run_id: str
    status: RunStatus
    plan_markdown: str


class ArtifactRead(BaseModel):
    """交付物读取契约(§7):内容已装载,附存储后端与体量。

    二进制交付物(截图/PDF 等)content 为空串,按 `content_type` 调用下载端点取字节。
    """

    id: str
    run_id: str
    kind: str
    title: str
    content: str
    storage: str
    size_bytes: int
    created_at: datetime
    # 文件名/内容类型/来源:旧客户端不传也能解析(有默认)
    filename: str | None = None
    content_type: str | None = None
    source: str = "report"


class ArtifactMetaRead(BaseModel):
    """交付物清单项(不含正文):列表页/下载入口用。"""

    id: str
    run_id: str
    kind: str
    title: str
    filename: str | None = None
    content_type: str | None = None
    size_bytes: int
    storage: str
    source: str = "report"
    created_at: datetime


class RunUsageTotals(BaseModel):
    """用量汇总(P1-E):run.usage.v1 事件按模型聚合后的加总部分。

    子代理回喂父 run 的 usage 也复用这一形状,故单独抽出来
    (RunUsageRead = 汇总 + by_model;SubagentRead.usage 只要汇总)。
    """

    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    #: 美元成本(网关按价目表估算);未计价调用按 0 计入,故这里的 0 也可能表示
    #: 「全部未计价」——account 侧的聚合会单独给出未计价条数。
    cost_usd: float = 0.0


class RunUsageModelRead(RunUsageTotals):
    """按模型拆分的用量(模型名来自网关回包,未知时为空串)。"""

    model: str = ""


class RunUsageRead(RunUsageTotals):
    """GET /runs/{id}/usage:整个 run 的模型用量投影(无采样时全零)。"""

    run_id: str
    by_model: list[RunUsageModelRead] = Field(default_factory=list)


class RunScoreCreate(BaseModel):
    """POST /runs/{id}/scores:人工评分(控制台点赞/点踩)。

    `value` 取 0/1(无用/有用);`name` 固定默认 `user-feedback`,
    便于 Langfuse 按分数名聚合;comment 可选写进 score 说明。
    """

    name: str = Field(default="user-feedback", min_length=1, max_length=50)
    value: float = Field(ge=0, le=1)
    comment: str | None = Field(default=None, max_length=500)


class RunScoreRead(BaseModel):
    """GET /runs/{id}/scores:评分事件投影(人工 + 规则基线)。"""

    id: str
    run_id: str
    name: str
    value: float
    comment: str | None = None
    source: str = "human"
    created_at: datetime


class SubagentRead(BaseModel):
    """子代理清单项(P1-E):父 run 视角下的子 run 摘要。

    summary 取父 run 里该子代理 item 最近一次完成摘要(未结束则为 None),
    与 spawn_subagent 工具回喂父 run 的内容一致。
    """

    run_id: str
    title: str
    agent_name: str | None = None
    status: RunStatus
    status_reason: str | None = None
    parent_run_id: str | None = None
    created_at: datetime
    usage: RunUsageTotals = Field(default_factory=RunUsageTotals)
    summary: str | None = None
