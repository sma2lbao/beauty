"""工具调用判定:把「PreHook → 审批策略 → 风险档位」收成一份。

四处执行点(对话循环、图 execute、图 tool_exec、对话确认)原先各写一遍这段
分支,已经出现漂移(危险操作在对话里拒绝、在任务图里进确认闸;写操作在对话里
默认出卡片、在任务图里自动执行)。漂移本身是**产品语义**,不该靠复制维持:

- ``ConfirmationMode.GATE``:任务图——写/危险都进确认闸,auto 一律 approved；
- ``ConfirmationMode.INLINE``:对话——写操作出就地确认卡,危险操作直接拒绝；
- ``ConfirmationMode.NONE``:对话但没有确认通道——写操作如实拒绝。

判定只产出"计划",不落库、不执行;调用方按计划出卡片/pending_writes/回喂。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from agent_orchestrator.graph.ports import (
    HOOK_EVENT_PRE_TOOL_USE,
    ApprovalPort,
    HookDecision,
    HookPort,
    build_hook_payload,
)
from agent_orchestrator.services.approval import match_rule
from agent_orchestrator.services.tool_runtime.audit import (
    DECISION_AUTO,
    DECISION_DENIED,
    DECISION_HOOK_DENIED,
    tool_error,
)

RISK_WRITE = "write"
RISK_DANGER = "danger"

#: 对话/任务图对"确认"的两种语义(见模块 docstring)。
CONFIRM_INLINE = "inline"
CONFIRM_GATE = "gate"
CONFIRM_NONE = "none"

#: 确认额度耗尽时的统一用户提示:直接引导重新授权或新建任务,停止返工。
CONFIRM_EXHAUSTED_PROMPT = (
    "危险操作确认次数已达上限,本次任务已停止返工。"
    "请重新授权该工具(在会话或账号工具审批策略中设为自动放行),"
    "或新建任务后重试。"
)


class ConfirmationMode(StrEnum):
    """确认通道的语义档位(不是存储位置)。"""

    INLINE = CONFIRM_INLINE
    GATE = CONFIRM_GATE
    NONE = CONFIRM_NONE


class PlanAction(StrEnum):
    """一次调用的执行计划。"""

    EXECUTE = "execute"
    CONFIRM = "confirm"
    REFUSE = "refuse"


@dataclass(frozen=True, slots=True)
class CallPlan:
    """判定结果:调用方只负责把计划落到自己的通道上。"""

    action: PlanAction
    risk: str
    decision: str
    approved: bool = False
    output: str | None = None
    explicit_auto: bool = False
    rule: Mapping[str, str] | None = None
    #: 本次拒绝是因为确认额度已耗尽(调用方据此停止返工并提示重新授权)
    confirm_exhausted: bool = False


@dataclass(frozen=True, slots=True)
class HookBase:
    """hook 请求体的公共字段(与 build_hook_payload 的入参同义)。"""

    account_id: str = ""
    conversation_id: str | None = None
    run_id: str | None = None


class HookRunner:
    """把 ``services.hooks.run_hooks`` 适配成 ``graph.ports.HookPort``。

    图内直接用注入的 HookPort;服务层(对话/确认)只有模块级函数,这里做一层
    极薄的签名适配,避免每个调用点各写一个包装类。
    """

    def __init__(self, run_hooks: Any) -> None:
        self._run_hooks = run_hooks

    async def run(
        self,
        hooks: Sequence[Mapping[str, Any]],
        event: str,
        payload: Mapping[str, Any],
    ) -> Any:
        return await self._run_hooks(hooks, event, payload)


async def run_pre_hook(
    *,
    hooks: HookPort,
    snapshot: Sequence[Mapping[str, Any]] | None,
    base: HookBase | None,
    name: str,
    arguments: str,
) -> Any:
    """只跑 PreToolUse(确认后重放等"不再求策略"的路径用)。"""
    context = base or HookBase()
    return await hooks.run(
        snapshot or [],
        HOOK_EVENT_PRE_TOOL_USE,
        build_hook_payload(
            HOOK_EVENT_PRE_TOOL_USE,
            account_id=context.account_id,
            conversation_id=context.conversation_id,
            run_id=context.run_id,
            tool=name,
            arguments=arguments,
        ),
    )


class ToolCallJudge:
    """一次调用的判定器:hook 端口与审批端口由调用方注入。"""

    def __init__(self, *, hooks: HookPort, approval: ApprovalPort) -> None:
        self._hooks = hooks
        self._approval = approval

    async def judge(
        self,
        *,
        name: str,
        arguments: str,
        risk: str,
        policies: Sequence[Mapping[str, str]] | None,
        hooks: Sequence[Mapping[str, Any]] | None,
        hook_base: HookBase | None,
        confirmation: ConfirmationMode,
        confirm_exhausted: bool = False,
    ) -> CallPlan:
        """先 PreHook(deny 短路),再审批策略,最后按确认档位给计划。

        hook deny 不进入策略求值、也不产生确认卡片——与四个旧实现一致。
        """
        base = hook_base or HookBase()
        pre = await self._hooks.run(
            hooks or [],
            HOOK_EVENT_PRE_TOOL_USE,
            build_hook_payload(
                HOOK_EVENT_PRE_TOOL_USE,
                account_id=base.account_id,
                conversation_id=base.conversation_id,
                run_id=base.run_id,
                tool=name,
                arguments=arguments,
            ),
        )
        if pre.decision is HookDecision.DENY:
            return CallPlan(
                PlanAction.REFUSE,
                risk,
                DECISION_HOOK_DENIED,
                output=tool_error(f"hook denied: {pre.reason}"),
            )
        action = str(self._approval.decide(policies, name, risk, arguments)).lower()
        rule = match_rule(policies, name, arguments)
        explicit_auto = (
            rule is not None and str(rule.get("action", "")).lower() == DECISION_AUTO
        )
        if action == "deny":
            message = f"工具 {name} 被账号审批策略禁止使用"
            if confirmation is ConfirmationMode.GATE:
                message += ",本次未执行"
            return CallPlan(
                PlanAction.REFUSE,
                risk,
                DECISION_DENIED,
                output=tool_error(message),
                explicit_auto=explicit_auto,
                rule=rule,
            )
        if action == "confirm":
            return _judge_confirm(
                risk=risk,
                confirmation=confirmation,
                confirm_exhausted=confirm_exhausted,
                explicit_auto=explicit_auto,
                rule=rule,
            )
        return _judge_auto(
            risk=risk,
            confirmation=confirmation,
            explicit_auto=explicit_auto,
            rule=rule,
        )


def _judge_confirm(
    *,
    risk: str,
    confirmation: ConfirmationMode,
    confirm_exhausted: bool,
    explicit_auto: bool,
    rule: Mapping[str, str] | None,
) -> CallPlan:
    """策略要求确认:任务图进闸,对话只接受写操作的就地确认。"""
    if risk != RISK_WRITE:
        if confirmation is ConfirmationMode.GATE:
            return _confirm_or_exhausted(risk, confirm_exhausted, explicit_auto, rule)
        return CallPlan(
            PlanAction.REFUSE,
            risk,
            # 对话里不执行危险操作,但 tool 帧仍如实标"曾要求确认"——旧的
            # 前端契约按 confirm 渲染(而不是 denied),这里保持不变。
            "confirm",
            output=tool_error("危险操作不允许在对话中执行,请提示用户改用「任务」发送"),
            explicit_auto=explicit_auto,
            rule=rule,
        )
    if confirmation is ConfirmationMode.NONE:
        return CallPlan(
            PlanAction.REFUSE,
            risk,
            DECISION_DENIED,
            output=tool_error(
                "写操作需要用户确认,当前对话不支持就地确认,请提示用户改用「任务」发送"
            ),
            explicit_auto=explicit_auto,
            rule=rule,
        )
    if confirmation is ConfirmationMode.GATE:
        return _confirm_or_exhausted(risk, confirm_exhausted, explicit_auto, rule)
    return CallPlan(
        PlanAction.CONFIRM,
        risk,
        "confirm",
        explicit_auto=explicit_auto,
        rule=rule,
    )


def _confirm_or_exhausted(
    risk: str,
    confirm_exhausted: bool,
    explicit_auto: bool,
    rule: Mapping[str, str] | None,
) -> CallPlan:
    if confirm_exhausted:
        return CallPlan(
            PlanAction.REFUSE,
            risk,
            DECISION_DENIED,
            output=tool_error(
                "危险操作确认次数已达上限,本次未执行;请重新授权该工具或新建任务后重试"
            ),
            explicit_auto=explicit_auto,
            rule=rule,
            confirm_exhausted=True,
        )
    return CallPlan(
        PlanAction.CONFIRM,
        risk,
        "confirm",
        explicit_auto=explicit_auto,
        rule=rule,
    )


def _judge_auto(
    *,
    risk: str,
    confirmation: ConfirmationMode,
    explicit_auto: bool,
    rule: Mapping[str, str] | None,
) -> CallPlan:
    """策略放行:任务图直接执行;对话里的写操作仍需就地确认。"""
    if confirmation is not ConfirmationMode.GATE and risk == RISK_WRITE:
        if explicit_auto:
            # 账号策略/会话授权显式放行:按已授权执行,不出卡片。
            return CallPlan(
                PlanAction.EXECUTE,
                risk,
                DECISION_AUTO,
                approved=True,
                explicit_auto=True,
                rule=rule,
            )
        if confirmation is ConfirmationMode.NONE:
            return CallPlan(
                PlanAction.REFUSE,
                risk,
                DECISION_DENIED,
                output=tool_error(
                    "写操作需要用户确认,当前对话不支持就地确认,"
                    "请提示用户改用「任务」发送"
                ),
                rule=rule,
            )
        return CallPlan(
            PlanAction.CONFIRM,
            risk,
            "confirm",
            rule=rule,
        )
    return CallPlan(
        PlanAction.EXECUTE,
        risk,
        DECISION_AUTO,
        approved=confirmation is ConfirmationMode.GATE or risk == RISK_WRITE,
        rule=rule,
    )
