"""LangGraph run 执行图的全局状态(§6 执行模型)。

节点只返回增量;results/rounds/tool_calls 用追加 reducer 聚合返工轮次与工具调用。
"""

from __future__ import annotations

from operator import add
from typing import Annotated, Any, TypedDict


class RunGraphState(TypedDict, total=False):
    """graph 全流程共享状态。"""

    run_id: str
    account_id: str
    #: 触发该 run 的会话(可空):hooks 请求体需要 conversation_id(§4.1)。
    conversation_id: str
    repo_ref: dict[str, Any]
    #: prepare 节点写入的实际检出结果(path/branch/resolved_commit/status 等)
    repo_checkout: dict[str, Any]
    workspace_id: str | None
    title: str
    goal: str
    acceptance_criteria: list[str]
    #: 计划声明的预期交付物:[{filename, kind, description, required}]
    expected_deliverables: list[dict[str, Any]]
    plan_markdown: str
    auto_approved: bool  # 审批闸自动放行(工具面里没有 DANGER 级工具)
    results: Annotated[list[str], add]
    rounds: Annotated[int, add]
    tool_calls: Annotated[list[dict[str, Any]], add]  # 工具调用审计(services 层落事件)
    extra_instructions: list[str]  # 用户追加指令(§6.5),在下一个边界并入上下文
    conversation_history: list[dict[str, str]]  # 对话多轮上下文(services 层建图时装载)
    # 长期记忆召回(§6.7):services 层起图时按目标检索并拼成提示块,节点只读不改;
    # 缺省=没召回(旧 checkpoint 兼容,节点统一用 .get 读)。
    memory_block: str
    # 上下文工程管线装配结果(§7.3):services 层起图前把渲染好的注入块与
    # 分段/策略快照写进 state,节点只读不改;缺省=没装配(旧 checkpoint 兼容)。
    context_block: str
    context_snapshot: dict[str, Any]
    # 任务清单(M4):services 层起图/resume 时从 runs.todos 装载,execute 节点在
    # 工具结果里拿到新清单后回写;缺省=无清单(旧 checkpoint 兼容,.get 读)。
    todos: list[dict[str, str]]
    skill_id: str  # Skill 绑定(run 创建时快照)
    skill_system_prompt: str  # Skill 的系统提示词
    # 子代理(P1-E):子 run 的角色名与角色提示词,由 services 层按 runs.agent_*
    # 注入;顶层 run 缺省(旧 checkpoint 兼容,节点统一用 .get 读)。
    agent_name: str
    agent_prompt: str
    # 上传技能包快照(P3):version_id/object_key/sha256/entrypoint/runtime/
    # network/timeout_seconds;内置技能无此项
    skill_package: dict[str, Any]
    allowed_tools: list[str]  # Skill 工具白名单;缺省=不限制,空表=不用工具
    # P0-4 审批策略快照:[{"tool": "name"|"*", "action": "auto"|"confirm"|"deny"}]
    # 由 services 层在起图时加载(节点纯函数,不查库);空表=按风险等级默认
    approval_policies: list[dict[str, str]]
    # P1-B 应用级 hooks 快照(design/hooks.md §5):services 层起图时按账号加载,
    # 节点只消费不查库;缺省=无 hook(旧 checkpoint 兼容,节点用 .get 读)。
    hooks: list[dict[str, Any]]
    tool_history: list[dict[str, Any]]  # 工具对话历史(execute ↔ tool_exec 间传递)
    pending_writes: list[dict[str, Any]]  # 待人工确认的写操作(§6.2)
    # 异步子代理(L2,docs/contracts/subagents.md):execute 收到 spawn 的入队回执后
    # 置待等待项,subagent_wait 是唯一 interrupt 点;回执以 user 消息写回
    # tool_history。缺省=无待等待项(旧 checkpoint 兼容,.get 读)。
    pending_subagents: list[dict[str, Any]]
    subagent_notices: list[dict[str, Any]]  # 最近一次唤醒带回的子代理回执
    writes_approved: bool  # 确认闸的判定结果
    confirm_cycles: Annotated[int, add]  # 确认轮次(上限见 nodes.MAX_CONFIRM_CYCLES)
    #: 确认额度耗尽:直接终止返工并提示重新授权/新建任务
    confirm_exhausted: bool
    # 交互提问(docs/contracts/tool-service.md §6.2):execute 遇到 interaction 工具
    # 调用后置待答问题,ask_gate 是唯一 interrupt 点;全部用 .get 读以兼容旧
    # checkpoint(发布说明要求 drain 在途 run,这里是兜底)。
    pending_question: dict[str, Any]
    question_answers: Annotated[list[dict[str, Any]], add]  # 每次回答一条
    ask_cycles: Annotated[int, add]  # 提问轮次(上限见 nodes.MAX_ASK_CYCLES)
    #: 交付正文:用户没要文件时的唯一交付形态,services 层直接作为会话回复展示。
    final_text: str
    artifact: dict[str, Any]  # 用户要文件型成果时的交付物(title/kind/content)
    verified: dict[str, bool]
    #: 验收明细(passed/checks/verdicts/summary 等,服务边界落 runs.verification)
    verification: dict[str, Any]
    #: prepare 阶段采样的工作区基线清单与可用标记
    workspace_baseline: list[dict[str, Any]]
    workspace_snapshot_available: bool
    workspace_snapshot_error: str | None
    workspace_snapshot_truncated: bool
    #: collect 阶段算出的本轮工作区变更(list[dict];不可用时为 None)
    workspace_changes: list[dict[str, Any]] | None
    final_status: str
    status_reason: str  # blocked/failed 的原因(由 status 决定含义)
