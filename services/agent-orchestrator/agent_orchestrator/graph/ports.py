"""执行图与 services 层之间的端口契约(架构 §4 依赖倒置)。

graph 包只依赖这里的 Protocol:节点需要的外界能力——模型调用、工具注册表、
token 预算、审批策略、正文增量——全部由 services 层在装配处注入(实现见
``services/runs.py`` 的 ``_graph_ports``),因此 ``graph/`` 不
import ``agent_orchestrator.services``,依赖方向固定为 services → graph。

运行期载体是 ``graph.runtime.GraphRuntime``:由调用方通过 LangGraph 的
invocation config 显式传入(键见 ``GRAPH_RUNTIME_KEY``),不使用进程级
上下文变量。未注入时回退到默认实例,只发生在直跑节点的单测里。
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

#: 工具风险值域里"危险操作"的取值(与 services.tools.ToolRisk.DANGER 对齐)。
RISK_DANGER = "danger"

#: 工具形态值域(与 common.tools.ToolKind 对齐):普通可执行 vs 需要用户输入。
#: interaction 工具不能 execute,只能由 execute 节点识别后走 ask_gate 中断。
KIND_FUNCTION = "function"
KIND_INTERACTION = "interaction"

#: 应用级 hooks 的事件值域(design/hooks.md §2.1)。graph 只关心工具两事件;
#: 会话/压缩事件由 services 层直接调 hooks 服务)。
HOOK_EVENT_PRE_TOOL_USE = "PreToolUse"
HOOK_EVENT_POST_TOOL_USE = "PostToolUse"
HOOK_EVENT_SESSION_START = "SessionStart"
HOOK_EVENT_SESSION_END = "SessionEnd"
HOOK_EVENT_PRE_COMPACT = "PreCompact"
#: 工具类事件(带 matcher;其余事件忽略 matcher)。
HOOK_TOOL_EVENTS = frozenset({HOOK_EVENT_PRE_TOOL_USE, HOOK_EVENT_POST_TOOL_USE})
#: §4.1 请求体里 arguments/result 的截断长度与尾注。
HOOK_ARGUMENT_CHARS = 8000
HOOK_TRUNCATED_SUFFIX = "…(truncated)"


class ApprovalDecision(StrEnum):
    """审批策略求值结果(graph 侧值域,services 侧枚举值与之对齐)。"""

    AUTO = "auto"
    CONFIRM = "confirm"
    DENY = "deny"


class DeltaSink(Protocol):
    """正文增量接收方(services 层实现):按批落成 run 事件。"""

    async def push(self, text: str, phase: str) -> None: ...


class ToolEventSink(Protocol):
    """工具事件接收方(services 层实现):完成即落库,进度按节流落库。

    ``record`` 是审计行 → ``run.tool.called.v1``;``progress`` 是展示进度
    (参数生成中/执行中)→ ``run.tool.progress.v1``,只用于"别看起来卡死"。
    两者都由节流/去重口径约束在 services 层,节点不关心。
    """

    async def record(self, record: Mapping[str, Any]) -> None: ...

    async def progress(self, progress: Mapping[str, Any]) -> None: ...


class ToolCallPort(Protocol):
    """模型请求的一次工具调用(arguments 为 JSON 字符串原文)。"""

    id: str
    name: str
    arguments: str


class ToolReplyPort(Protocol):
    """模型回复:正文与(可选)工具调用。"""

    content: str
    tool_calls: Sequence[ToolCallPort]


class LLMPort(Protocol):
    """模型调用端口:OpenAI 风格消息进,正文/工具调用出。"""

    async def complete(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        tools: list[dict[str, Any]] | None = None,
    ) -> ToolReplyPort: ...

    def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[str]: ...


class ToolkitPort(Protocol):
    """工具注册表端口(按名字执行工具、读取风险等级)。"""

    def __len__(self) -> int: ...

    @property
    def has_dangerous(self) -> bool: ...

    def extended(self, specs: list[Any]) -> ToolkitPort: ...

    def restricted(self, allowed: list[str]) -> ToolkitPort: ...

    def risk(self, name: str) -> str: ...

    def kind(self, name: str) -> str:
        """工具形态:KIND_FUNCTION 或 KIND_INTERACTION(未知名字回落 function)。"""
        ...

    def validate_call(self, name: str, arguments: str) -> list[str]:
        """执行前参数预校验;返回错误描述列表,空列表表示通过。

        交互工具(ask_question)在中断前必须校验参数——中断点之前零副作用,
        参数非法时回 tool_error 给模型重试,而不是挂起一个坏问题。
        """
        ...

    def schemas(self) -> list[dict[str, Any]]: ...

    async def execute(
        self,
        name: str,
        arguments: str,
        *,
        tool_call_id: str | None = None,
        approved: bool = False,
        idempotency_key: str | None = None,
    ) -> str:
        """执行一次工具调用(失败以错误信封回喂,不向图抛异常)。

        - tool_call_id:模型给出的调用 id,用于服务端幂等与审计关联;
          缺省由实现生成一个;
        - idempotency_key:跨 attempt 稳定的幂等键(有 run 的写操作才有),
          崩溃恢复后同一逻辑调用重放而不是重跑;只读调用不传;
        - approved:审批流程已放行(策略 auto 或人工确认之后),**不等于**
          人工确认本身——对话路径/只读调用不传,执行图里确认后的写操作才传
          True,服务端据此校验写操作的风险下限。
        """
        ...


class CancellationPort(Protocol):
    """取消探针(design/recovery.md §9):节点边界问"这个 run 还该继续吗"。

    实现由 services 层提供(查 run.status),graph 侧只消费布尔结论;
    未注入时用 _NullCancellation,恒为否。
    """

    async def is_cancelled(self) -> bool: ...


class _NullCancellation:
    """默认实现:未注入取消探针时恒为"未取消"。"""

    async def is_cancelled(self) -> bool:
        return False


class BoundaryPort(Protocol):
    """节点边界栅(design/recovery.md §9):节点开工前把上一段变化落库。

    取消信号写在库里的 run.status 上;执行方若整段图都不提交,取消方在另一个
    连接上就永远写不进去(SQLite 库级写锁、PG 行锁皆然)。边界提交让"取消"
    在两次节点之间可被看见,也是崩溃后 checkpoint 之外唯一已确认的进展。
    默认实现不做事(调用方自己没有事务可管)。
    """

    async def before_node(self) -> None: ...


class _NullBoundary:
    """默认实现:不提交。"""

    async def before_node(self) -> None:
        return None


class UsagePort(Protocol):
    """run 级 token 预算闸(无采集器/未配置时由实现自行 no-op)。"""

    def check_budget(self) -> None: ...


class ApprovalPort(Protocol):
    """审批策略引擎:给定账号策略与工具风险,求本次调用的审批动作。"""

    def decide(
        self,
        policies: Sequence[Mapping[str, str]] | None,
        tool: str,
        risk: str,
        arguments: Mapping[str, Any] | str | None = None,
    ) -> ApprovalDecision: ...


class HookDecision(StrEnum):
    """hook 决策(graph 侧值域,与 services.hooks 响应解析结果对齐)。

    allow=继续(仍要走审批策略);deny 仅 PreToolUse 生效;skip 仅 PreCompact 生效。
    """

    ALLOW = "allow"
    DENY = "deny"
    SKIP = "skip"


@dataclass(frozen=True, slots=True)
class HookOutcome:
    """一次 hooks 串行求值的结果:decision + 可回喂的 reason/note。"""

    decision: HookDecision = HookDecision.ALLOW
    reason: str = ""
    note: str = ""


class HookPort(Protocol):
    """应用级 hooks 执行器:按事件串行请假账号 hook(无 hook 时零开销放行)。"""

    async def run(
        self,
        hooks: Sequence[Mapping[str, Any]],
        event: str,
        payload: Mapping[str, Any],
    ) -> HookOutcome: ...


class _NullHooks:
    """默认实现:未注入真实 runner 时直接放行(单测/未配置场景)。"""

    async def run(
        self,
        hooks: Sequence[Mapping[str, Any]],
        event: str,
        payload: Mapping[str, Any],
    ) -> HookOutcome:
        del hooks, event, payload
        return HookOutcome()


def _hook_text(value: object) -> str:
    """§4.1:arguments/result 截断到 8000 字符,尾部标注 (truncated)。"""
    text = "" if value is None else str(value)
    if len(text) <= HOOK_ARGUMENT_CHARS:
        return text
    return text[:HOOK_ARGUMENT_CHARS] + HOOK_TRUNCATED_SUFFIX


def build_hook_payload(
    event: str,
    *,
    account_id: str,
    conversation_id: str | None = None,
    run_id: str | None = None,
    tool: str | None = None,
    arguments: object = None,
    result: object = None,
    tokens_before: int | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """§4.1 请求体:与该事件无关的字段省略,不塞 None/空串。"""
    payload: dict[str, Any] = {"account_id": account_id}
    if conversation_id:
        payload["conversation_id"] = conversation_id
    if run_id:
        payload["run_id"] = run_id
    if tool:
        payload["tool"] = tool
    if arguments is not None:
        payload["arguments"] = _hook_text(arguments)
    if result is not None:
        payload["result"] = _hook_text(result)
    if tokens_before is not None:
        payload["tokens_before"] = int(tokens_before)
    if reason:
        payload["reason"] = reason
    return payload


#: PostToolUse note 的追加格式(§6.2):只改模型可见内容,不改审计/投影。
HOOK_NOTE_PREFIX = "\n\n[hook note] "


def append_hook_note(output: str, outcome: HookOutcome) -> str:
    """把 PostToolUse 的 note 追加到工具输出尾部(无 note 时原样返回)。"""
    if not outcome.note:
        return output
    return f"{output}{HOOK_NOTE_PREFIX}{outcome.note}"


class OffloadedOutputLike(Protocol):
    """offload 决策结果(§6.6):回喂模型的正文 + 合并进审计记录的字段。

    record 为 None 表示未 offload(或实现降级);非空时由 graph 侧原样并入
    _record 的审计字段(offloaded/offload_path/original_chars 等)。
    """

    content: str
    record: Mapping[str, Any] | None


class OffloadPort(Protocol):
    """大工具结果 offload 口(§6.6):超阈值落盘,模型只看引用信封。

    graph 侧只依赖本协议与结果的 .content/.record——落盘位置、配额、沙箱
    上下文与失败降级都由 services 层实现;未注入时行为与改造前一致。
    """

    async def maybe_offload(self, tool_name: str, output: str) -> OffloadedOutputLike:
        """决定是否 offload;不满足条件时原样返回 output 且 record=None。"""
        ...


#: 账号 → 基础工具注册表(services 层按需装配,可为 None 表示无工具)。
ToolkitFactory = Callable[[str], ToolkitPort]
#: 账号 → 外部工具(如 MCP)的 specs;graph 侧不关心具体类型,交给注册表合并。
ToolExtrasFactory = Callable[[str], Awaitable[list[Any]]]
#: 空工具注册表工厂:只有外部工具、没有基础工具工厂时用它兜底合并。
EmptyToolkitFactory = Callable[[], ToolkitPort]


class WorkspaceSnapshotPort(Protocol):
    """会话工作区清单/读取端口(prepare/collect/verify 节点用;未启用沙箱时返回 None)。"""

    async def manifest(
        self, account_id: str, scope_key: str
    ) -> tuple[list[dict[str, Any]], bool] | None: ...

    async def read_bytes(
        self, account_id: str, scope_key: str, path: str
    ) -> bytes | None: ...

    async def ensure_repo(
        self,
        account_id: str,
        scope_key: str,
        repo_ref: dict[str, Any],
        workspace_id: str | None,
    ) -> dict[str, Any] | None: ...


class _NullWorkspaceSnapshot:
    """默认实现:无沙箱/单测路径,不参与工作区基线 diff。"""

    async def manifest(
        self, account_id: str, scope_key: str
    ) -> tuple[list[dict[str, Any]], bool] | None:
        del account_id, scope_key
        return None

    async def read_bytes(
        self, account_id: str, scope_key: str, path: str
    ) -> bytes | None:
        del account_id, scope_key, path
        return None

    async def ensure_repo(
        self,
        account_id: str,
        scope_key: str,
        repo_ref: dict[str, Any],
        workspace_id: str | None,
    ) -> dict[str, Any] | None:
        del account_id, scope_key, repo_ref, workspace_id
        return None


class _NullUsage:
    """默认预算闸:不限制(只在未注入真实实现的单测路径生效)。"""

    def check_budget(self) -> None:
        return


class RiskDefaultApproval:
    """默认策略引擎:忽略账号策略表,只按风险等级回落到既有默认值。

    生产装配注入 services.approval 的真实实现(含账号策略表);这里只是
    未注入时的保守兜底——DANGER 一律要确认,其余自动放行。
    """

    def decide(
        self,
        policies: Sequence[Mapping[str, str]] | None,
        tool: str,
        risk: str,
        arguments: Mapping[str, Any] | str | None = None,
    ) -> ApprovalDecision:
        del policies, tool, arguments
        if risk == RISK_DANGER:
            return ApprovalDecision.CONFIRM
        return ApprovalDecision.AUTO


@dataclass(frozen=True, slots=True)
class GraphPorts:
    """一次图调用的外界能力集合(不可变,由装配方构造)。"""

    usage: UsagePort = field(default_factory=_NullUsage)
    approval: ApprovalPort = field(default_factory=RiskDefaultApproval)
    hooks: HookPort = field(default_factory=_NullHooks)
    #: 取消探针:节点在安全边界问"还该继续吗"(见 graph/cancellation.py)。
    cancel: CancellationPort = field(default_factory=_NullCancellation)
    #: 节点边界提交:节点开工前把上一段变化落库(见 design/recovery.md §9)。
    boundary: BoundaryPort = field(default_factory=_NullBoundary)
    #: 仅 extras、无基础工具时用来合并;None 表示装配方未提供(遇到即报错)。
    empty_toolkit: EmptyToolkitFactory | None = None
    #: 工作区清单:prepare/collect 采集基线与 diff(默认关闭)
    workspace: WorkspaceSnapshotPort = field(default_factory=_NullWorkspaceSnapshot)
