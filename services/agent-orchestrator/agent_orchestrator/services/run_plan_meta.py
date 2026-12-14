"""计划与验收元数据的服务边界持久化。

图节点是纯函数:plan 节点返回 ``plan_markdown`` / ``acceptance_criteria`` /
``expected_deliverables``,verify 节点返回 ``verification``;这里负责把这些增量
落到 ``runs`` 行,并在用户编辑计划时重新解析 Markdown。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agent_orchestrator.graph.plan_parse import (
    merge_acceptance_criteria,
    parse_plan_markdown,
    sanitize_expected_deliverables,
)
from agent_orchestrator.models.runs import Run


def _sanitize_criteria(raw: Any) -> list[str] | None:
    if not isinstance(raw, list):
        return None
    return merge_acceptance_criteria(
        [str(item) for item in raw if str(item).strip()], []
    )


def apply_plan_state(run: Run, values: Mapping[str, Any]) -> None:
    """把图返回的状态增量写回 run(幂等;缺字段时保留原值)。"""
    markdown = values.get("plan_markdown")
    if isinstance(markdown, str):
        run.plan_markdown = markdown
    criteria = _sanitize_criteria(values.get("acceptance_criteria"))
    if criteria is not None:
        run.acceptance_criteria = criteria
    deliverables = values.get("expected_deliverables")
    if isinstance(deliverables, list):
        run.expected_deliverables = sanitize_expected_deliverables(deliverables)
    verification = values.get("verification")
    if isinstance(verification, dict):
        run.verification = verification


def apply_plan_edit(run: Run, markdown: str) -> dict[str, Any]:
    """审批前编辑计划:重新解析验收标准/预期交付物并返回图状态增量。

    用户显式传入(criteria 中不属于旧计划解析结果的部分)保留在新计划之前;
    旧计划解析出的 criteria 随计划正文一起被替换,避免删除的条款阴魂不散。
    """
    old_parsed, _ = parse_plan_markdown(run.plan_markdown or "")
    old_parsed_set = set(old_parsed)
    fixed_criteria = [
        item for item in (run.acceptance_criteria or []) if item not in old_parsed_set
    ]
    parsed_criteria, parsed_deliverables = parse_plan_markdown(markdown)
    criteria = merge_acceptance_criteria(fixed_criteria, parsed_criteria)
    deliverables = [item.as_dict() for item in parsed_deliverables]
    run.plan_markdown = markdown
    run.acceptance_criteria = criteria
    run.expected_deliverables = deliverables
    return {
        "plan_markdown": markdown,
        "acceptance_criteria": criteria,
        "expected_deliverables": deliverables,
    }
