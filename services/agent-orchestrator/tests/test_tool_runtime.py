"""共享工具执行内核:判定(decision)与执行(runner)的契约测试。

这层是四处执行点(对话循环/图 execute/图 tool_exec/对话确认)的唯一实现,
因此这里只锁"语义"——钩子先于策略、危险操作在对话拒绝/在图进闸、写操作在
对话默认出卡片、执行记录不受 PostHook note 影响。
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

from agent_orchestrator.graph.ports import HookDecision, HookOutcome
from agent_orchestrator.services.approval import ApprovalAction
from agent_orchestrator.services.tool_runtime import (
    ConfirmationMode,
    HookBase,
    ToolCallJudge,
    execute_tool_call,
    run_pre_hook,
)
from agent_orchestrator.services.tool_runtime.decision import PlanAction


class FakeHooks:
    def __init__(self, outcome: HookOutcome | None = None) -> None:
        self.outcome = outcome or HookOutcome()
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def run(self, hooks, event, payload):
        self.calls.append((event, dict(payload)))
        return self.outcome


class FakeApproval:
    def __init__(self, action: Any = ApprovalAction.AUTO) -> None:
        self.action = action
        self.calls = 0

    def decide(self, policies, tool, risk, arguments=None):
        self.calls += 1
        return self.action


class FakeToolkit:
    def __init__(self, output: str = '{"ok": true}') -> None:
        self.output = output
        self.calls: list[dict[str, Any]] = []

    async def execute(self, name, arguments, **kwargs):
        self.calls.append({"name": name, "arguments": arguments, **kwargs})
        return self.output


class FakeOffloader:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def maybe_offload(self, tool_name, output):
        self.calls.append((tool_name, output))
        return SimpleNamespace(content="offloaded", record={"offloaded": True})


async def _judge(
    *,
    mode: ConfirmationMode,
    risk: str,
    policy: Any = ApprovalAction.AUTO,
    hook: HookOutcome | None = None,
    policies: list[dict[str, str]] | None = None,
    confirm_exhausted: bool = False,
):
    hooks = FakeHooks(hook)
    approval = FakeApproval(policy)
    judge = ToolCallJudge(hooks=hooks, approval=approval)
    plan = await judge.judge(
        name="demo",
        arguments="{}",
        risk=risk,
        policies=policies,
        hooks=[{"id": "hook-1"}],
        hook_base=HookBase(account_id="a1", conversation_id="c1"),
        confirmation=mode,
        confirm_exhausted=confirm_exhausted,
    )
    return plan, hooks, approval


async def test_hook_deny_short_circuits_policy() -> None:
    plan, hooks, approval = await _judge(
        mode=ConfirmationMode.GATE,
        risk="write",
        hook=HookOutcome(HookDecision.DENY, reason="维护窗口"),
    )
    assert plan.action is PlanAction.REFUSE
    assert plan.decision == "hook_denied"
    assert "维护窗口" in (plan.output or "")
    # PreHook 只跑一次,且策略根本没有被求值
    assert len(hooks.calls) == 1
    assert approval.calls == 0


async def test_policy_deny_message_differs_between_profiles() -> None:
    gate, _, _ = await _judge(
        mode=ConfirmationMode.GATE, risk="read", policy=ApprovalAction.DENY
    )
    inline, _, _ = await _judge(
        mode=ConfirmationMode.INLINE, risk="read", policy=ApprovalAction.DENY
    )
    assert gate.decision == "denied"
    assert ",本次未执行" in (gate.output or "")
    assert inline.decision == "denied"
    assert ",本次未执行" not in (inline.output or "")


async def test_danger_is_refused_in_chat_but_gated_in_task() -> None:
    inline, _, _ = await _judge(
        mode=ConfirmationMode.INLINE, risk="danger", policy=ApprovalAction.CONFIRM
    )
    assert inline.action is PlanAction.REFUSE
    # 旧 tool 帧契约:危险操作标 confirm(不是 denied),ok=False 由结果信封决定
    assert inline.decision == "confirm"
    assert "「任务」" in (inline.output or "")

    gate, _, _ = await _judge(
        mode=ConfirmationMode.GATE, risk="danger", policy=ApprovalAction.CONFIRM
    )
    assert gate.action is PlanAction.CONFIRM


async def test_confirm_cycles_exhausted_refuses() -> None:
    plan, _, _ = await _judge(
        mode=ConfirmationMode.GATE,
        risk="danger",
        policy=ApprovalAction.CONFIRM,
        confirm_exhausted=True,
    )
    assert plan.action is PlanAction.REFUSE
    assert "确认次数已达上限" in (plan.output or "")


async def test_chat_write_defaults_to_inline_confirmation() -> None:
    plan, _, _ = await _judge(mode=ConfirmationMode.INLINE, risk="write")
    assert plan.action is PlanAction.CONFIRM


async def test_chat_write_explicit_auto_executes_approved() -> None:
    plan, _, _ = await _judge(
        mode=ConfirmationMode.INLINE,
        risk="write",
        policies=[{"tool": "demo", "action": "auto"}],
    )
    assert plan.action is PlanAction.EXECUTE
    assert plan.approved is True
    assert plan.explicit_auto is True


async def test_chat_write_without_channel_refuses() -> None:
    plan, _, _ = await _judge(mode=ConfirmationMode.NONE, risk="write")
    assert plan.action is PlanAction.REFUSE
    assert "不支持就地确认" in (plan.output or "")


async def test_chat_read_executes_without_approval_floor() -> None:
    plan, _, _ = await _judge(mode=ConfirmationMode.INLINE, risk="read")
    assert plan.action is PlanAction.EXECUTE
    assert plan.approved is False


async def test_task_auto_executes_with_approval_floor() -> None:
    plan, _, _ = await _judge(mode=ConfirmationMode.GATE, risk="read")
    assert plan.action is PlanAction.EXECUTE
    assert plan.approved is True


async def test_run_pre_hook_builds_run_scoped_payload() -> None:
    hooks = FakeHooks()
    outcome = await run_pre_hook(
        hooks=hooks,
        snapshot=[{"id": "h1"}],
        base=HookBase(account_id="a1", conversation_id="c1", run_id="r1"),
        name="demo",
        arguments="{}",
    )
    assert outcome.decision is HookDecision.ALLOW
    event, payload = hooks.calls[0]
    assert event == "PreToolUse"
    assert payload["account_id"] == "a1"
    assert payload["conversation_id"] == "c1"
    assert payload["run_id"] == "r1"


async def test_execute_builds_record_before_post_hook() -> None:
    toolkit = FakeToolkit('{"content": "ok"}')
    hooks = FakeHooks(HookOutcome(note="noted"))
    recorded: list[Any] = []
    outcome = await execute_tool_call(
        toolkit=toolkit,
        name="read",
        arguments="{}",
        tool_call_id="call-1",
        risk="read",
        decision="auto",
        approved=False,
        hooks=hooks,
        hook_snapshot=[{"id": "h1"}],
        hook_base=HookBase(account_id="a1", conversation_id="c1"),
        on_recorded=recorded.append,
    )
    assert toolkit.calls == [
        {
            "name": "read",
            "arguments": "{}",
            "tool_call_id": "call-1",
            "approved": False,
            "idempotency_key": None,
        }
    ]
    assert outcome.record["ok"] is True
    assert outcome.record["decision"] == "auto"
    # 过程项/审计只看执行结果,PostHook note 只进回喂正文
    assert recorded[0].record["detail"] == '{"content": "ok"}'
    assert outcome.output.endswith("[hook note] noted")
    assert hooks.calls[0][0] == "PostToolUse"


async def test_execute_offloads_before_record_and_on_output_sees_raw() -> None:
    raw = "x" * 5000
    toolkit = FakeToolkit(raw)
    offloader = FakeOffloader()
    seen: list[str] = []
    outcome = await execute_tool_call(
        toolkit=toolkit,
        name="read",
        arguments="{}",
        tool_call_id="call-1",
        risk="read",
        decision="auto",
        approved=False,
        offloader=offloader,
        on_output=seen.append,
    )
    assert seen == [raw]
    assert offloader.calls == [("read", raw)]
    assert outcome.output == "offloaded"
    assert outcome.record["offloaded"] is True


async def test_execute_missing_toolkit_skips_offload() -> None:
    offloader = FakeOffloader()
    outcome = await execute_tool_call(
        toolkit=None,
        name="write",
        arguments="{}",
        tool_call_id="call-1",
        risk="write",
        decision="approved",
        approved=True,
        offloader=offloader,
        missing_toolkit_output="工具未配置,写操作未执行",
    )
    assert offloader.calls == []
    assert outcome.record["ok"] is False
    assert json.loads(outcome.output)["error"] == "工具未配置,写操作未执行"
