"""对话域 DTO(pydantic):与 ORM 模型分离,传输契约不泄漏存储细节。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from agent_orchestrator.schemas.repo import RepoRef
from agent_orchestrator.schemas.runs import RunRead


class ConversationCreate(BaseModel):
    """建对话:标题可空(首条消息会自动定题)。

    workspace_id 显式指定对话所属工作区(不存在 → 404 workspace.not_found);
    不传则落账号默认工作区(workspace 客户端未启用/不可达时降级为空,不阻断建对话)。
    """

    title: str | None = Field(default=None, max_length=200)
    workspace_id: str | None = Field(default=None, max_length=32)
    # 会话级模型偏好(P1-G):消息级显式指定优先于它,都为空走网关默认
    model: str | None = Field(default=None, min_length=1, max_length=120)
    repo_ref: RepoRef | None = None


class ConversationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    workspace_id: str | None = None
    model: str | None = None
    repo_ref: dict[str, Any] | None = None
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None = None


class ConversationPage(BaseModel):
    """会话列表分页:keyset 游标,避免 offset 漂移。"""

    items: list[ConversationRead]
    next_cursor: str | None = None


class ConversationUpdate(BaseModel):
    """会话局部更新:重命名 / 归档 / 取消归档(至少一项)。"""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    archived: bool | None = None
    # 模型偏好:显式给出才更新(None = 不改);空串非法(用 message 级覆盖)
    model: str | None = Field(default=None, min_length=1, max_length=120)


class ConversationDetail(ConversationRead):
    """详情:附当前进行中的 run(前端据此接 SSE 事件流)。

    active_run_id 的口径与对话页的"进行中"一致:
    completed/failed/blocked 之外的状态都算(blocked 需人工 resume,
    新消息会另开 run;且 blocked 的 SSE 不会自动收尾,不该挂流)。
    """

    active_run_id: str | None


class AttachmentRead(BaseModel):
    """附件元数据(正文走 /attachments/{id} 下载,不塞进消息 JSON)。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    conversation_id: str
    message_id: str | None
    filename: str
    content_type: str
    size_bytes: int
    created_at: datetime


#: 内容引用的类别(P1):知识库文档 / 交付物 / 沙箱文件。
#: 技能与 MCP 是"能力绑定",走 skill_id / mcp_server_ids,不落在这里。
ContextRefKind = Literal[
    "knowledge_document", "artifact", "sandbox_file", "message", "memory"
]


class ContextRefCreate(BaseModel):
    """用户显式引用的资料:只传 kind + id,标题与正文由服务端解析。

    只信 id 不信标题,避免客户端伪造引用内容;单条 id 上限 400 字符
    (沙箱文件是绝对路径,比其他 id 长)。
    """

    kind: ContextRefKind
    id: str = Field(min_length=1, max_length=400)


class ContextRefRead(BaseModel):
    """消息回显的引用快照:title 落库时由服务端解析结果填。"""

    kind: ContextRefKind
    id: str
    title: str = ""


class MessageCreate(BaseModel):
    """发消息:content 即对话内容/任务目标;mode 是"发送方式"。

    mode 只表达用户希望怎么发,实际怎么处理由分流决定、见
    MessagePostResult.mode:auto = 自动分流(默认)/ chat = 直接对话 /
    task = 作为任务执行(建 run 或并入当前 run 的追加指令)。
    """

    content: str = Field(min_length=1, max_length=2000)
    mode: Literal["auto", "chat", "task"] = "auto"
    attachment_ids: list[str] = Field(default_factory=list, max_length=5)
    skill_id: str | None = Field(default=None, max_length=80)
    # 本条消息的模型覆盖(P1-G):优先级 message > conversation > 网关默认
    model: str | None = Field(default=None, min_length=1, max_length=120)
    # 显式引用的 MCP server(最多 10 个):非空时本次只装配这些 server 的工具
    mcp_server_ids: list[str] = Field(default_factory=list, max_length=10)
    # 显式引用的资料(P1):正文由服务端按 id 解析后注入,最多 10 条
    context_refs: list[ContextRefCreate] = Field(default_factory=list, max_length=10)
    # 显式引用的连接器 provider(最多 10 个):非空时本次只用这些连接器的工具
    connector_providers: list[str] = Field(default_factory=list, max_length=10)


class RewriteMessage(BaseModel):
    """重写最后一轮(interaction-closure §2.1):content 语义随目标角色变化。

    - 目标 user(编辑重发):content 必填,新正文覆盖原消息并删其后消息;
    - 目标 assistant(重新生成):content 必须省略/为空,复用前一条 user 消息。
    """

    content: str | None = Field(default=None, max_length=2000)


class TurnTokensRead(BaseModel):
    """一轮/会话的 token 用量(缓存字段已包含在 prompt 内)。"""

    prompt: int = 0
    completion: int = 0
    total: int = 0
    cache_read: int = 0
    cache_write: int = 0
    uncached_input: int = 0
    cache_hit_rate: float | None = None
    cost_usd: float | None = None


class TurnContextBreakdownRead(BaseModel):
    """上下文分项(估算值,已按 prompt_tokens 归一)。"""

    system_prompt: int = 0
    tool_definitions: int = 0
    conversation_messages: int = 0
    other: int = 0
    estimated: bool = True


class TurnContextRead(BaseModel):
    """本轮结束后的上下文基线:used = 最近一次调用 prompt + completion。"""

    used_tokens: int | None = None
    window_tokens: int | None = None
    ratio: float | None = None
    breakdown: TurnContextBreakdownRead | None = None


class TurnModelUsageRead(BaseModel):
    model: str
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float | None = None


class TurnStatsRead(BaseModel):
    """单轮统计快照(SSE stats 帧 / 消息回放 / 会话聚合共用)。"""

    model: str = "unknown"
    calls: int = 0
    tool_calls: int = 0
    ttft_ms: int | None = None
    first_text_ms: int | None = None
    model_ms: int = 0
    tool_ms: int = 0
    generation_ms: int | None = None
    #: 有效解码子集(流式 + 有效 generation_ms)的输出 token;会话级 TPS 的分子
    generated_tokens: int = 0
    tps: float | None = None
    tokens: TurnTokensRead = Field(default_factory=TurnTokensRead)
    context: TurnContextRead | None = None
    by_model: list[TurnModelUsageRead] = Field(default_factory=list)


class ConversationStatsRead(BaseModel):
    """会话级统计聚合(GET /conversations/{id}/stats)。"""

    conversation_id: str
    turns: int = 0
    steps: int = 0
    model_ms: int = 0
    tool_ms: int = 0
    avg_ttft_ms: int | None = None
    tps: float | None = None
    tokens: TurnTokensRead = Field(default_factory=TurnTokensRead)
    by_model: list[TurnModelUsageRead] = Field(default_factory=list)
    context: TurnContextRead | None = None


class MessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    conversation_id: str
    run_id: str | None
    role: str
    content: str
    mcp_server_ids: list[str] = Field(default_factory=list)
    # 旧消息没有这两列快照时按空列表回显(迁移 server_default='[]')
    context_refs: list[ContextRefRead] = Field(default_factory=list)
    connector_providers: list[str] = Field(default_factory=list)
    # 本轮工具调用的展示快照(与 run.tool.called.v1 的展示字段同形);旧消息为空
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    # 本轮统计快照(旧消息/run 投影消息为空);刷新后回放用
    stats: TurnStatsRead | None = None
    created_at: datetime


class ToolConfirmationConfirmRequest(BaseModel):
    """确认写操作时的授权范围(P1-A):不传等价 once。

    - once:只放行这一次;
    - session:本会话内同名工具以后自动放行(落会话授权);
    - always:永远放行该工具(落账号级 auto 策略)。
    """

    grant: Literal["once", "session", "always"] = "once"


class ToolConfirmationConfirmResult(BaseModel):
    """确认写操作的响应(字段名与前端已约定,不得改名)。

    - ok / error_code / result_text 是工具执行的原始结果投影:
      成功 ok=true、error_code 为空;失败 ok=false、error_code 是工具错误码;
    - message_id 是本次确认落的 assistant 消息 id(前端据此把结果插入对话)。
    """

    confirmation_id: str
    status: Literal["confirmed"]
    ok: bool
    error_code: str | None = None
    result_text: str | None = None
    message_id: str


class ToolConfirmationCancelResult(BaseModel):
    """取消写操作的响应(字段名与前端已约定,不得改名)。"""

    confirmation_id: str
    status: Literal["cancelled"]


class MessagePostResult(BaseModel):
    """发消息的结果:前端据此决定接哪个 run 的 SSE、是否刷新对话列表。

    - mode=chat:简单对话——reply 是 assistant 的直接回复,run 为空(没建任务);
    - mode=run_created:新开了任务——run 是新 run,reply 为空;
    - mode=instruction_queued:并入进行中的任务——run 是该 run,reply 为空。
    """

    message: MessageRead
    run: RunRead | None = None
    reply: MessageRead | None = None
    mode: Literal["chat", "run_created", "instruction_queued"]
