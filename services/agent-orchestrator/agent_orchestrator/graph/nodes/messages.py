"""执行图的消息拼装:execute 系统提示、工具调用/结果消息与清单回写增量。

自 graph/nodes.py 拆出,行为与提示文本不变。
"""

from __future__ import annotations

import json
from typing import Any

from agent_orchestrator.graph.plan_nodes import (
    _context_block,
    _instructions_block,
    _todo_block,
)
from agent_orchestrator.graph.ports import ToolReplyPort
from agent_orchestrator.graph.repo_context import repo_block
from agent_orchestrator.graph.state import RunGraphState
from agent_orchestrator.graph.todos import TODO_TOOL_NAME, sanitize_todos

EXECUTE_SYSTEM_PROMPT = (
    "你是任务执行助手。依据目标与计划执行,输出本轮执行结果小结:"
    "2-6 行要点,直接给结果,不要寒暄。"
    "要产出**可运行的成品**(网页、小游戏、可视化、图表等)时,必须用 write 把成品"
    "写成工作区里的文件:单文件、CSS/JS 内联,放在工作区根目录(如 snake.html),"
    "并在小结里给出文件路径——交付阶段会把这个文件作为独立交付物交给用户。"
    "工作区里已有同名文件不算本次完成:必须用 write 覆盖成本次成品,"
    "不要只 read 一遍旧文件就收工(旧文件可能是上一轮 run 留下的)。"
    "用户没有明确要文件/文档时,不要把答案或说明写成工作区文件:"
    "结果会作为会话回复直接展示,不需要额外落文件。"
    "小结只写要点与路径,不要把源码整段贴出来。"
)


def _expected_deliverables_block(state: RunGraphState) -> str:
    items = state.get("expected_deliverables") or []
    if not items:
        return ""
    lines = ["\n\n预期交付物(必须写进工作区):"]
    for item in items:
        marker = "必选" if item.get("required", True) else "可选"
        filename = item.get("filename") or "(未命名)"
        kind = item.get("kind") or "file"
        description = item.get("description") or ""
        lines.append(f"- [{marker}] {filename} | {kind} | {description}")
    return "\n".join(lines)


def _verify_feedback_block(state: RunGraphState) -> str:
    feedback = state.get("verify_feedback") or []
    if not feedback:
        return ""
    lines = "\n".join(f"- {item}" for item in feedback)
    return f"\n\n上一轮未通过的验收项(必须修复):\n{lines}"


def _execute_messages(state: RunGraphState) -> list[dict[str, Any]]:
    done = "\n".join(state.get("results") or []) or "(尚无)"
    return [
        {
            "role": "system",
            "content": (
                EXECUTE_SYSTEM_PROMPT + _context_block(state) + _todo_block(state)
            ),
        },
        {
            "role": "user",
            "content": (
                f"目标:{state.get('goal', '')}\n\n"
                f"计划:\n{state.get('plan_markdown', '')}\n\n"
                f"已完成的结果:\n{done}\n\n请执行下一步并输出结果小结。"
                f"{repo_block(state)}"
                f"{_expected_deliverables_block(state)}"
                f"{_verify_feedback_block(state)}"
                f"{_instructions_block(state)}"
            ),
        },
    ]


def _todos_update(name: str, output: str) -> list[dict[str, str]] | None:
    """工具结果里带清单(todo_write 成功信封)时取出,供节点回写 state。

    解析失败返回 None:回写是增强,不能因为脏结果打断执行——与"工具失败回喂
    错误文本"同一个降级思路。清单很小,offload 不会命中,但仍按原样防御。
    """

    if name != TODO_TOOL_NAME or not output:
        return None
    try:
        payload = json.loads(output)
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict) or "todos" not in payload:
        return None
    return sanitize_todos(payload.get("todos"))


def _todos_state(todos: list[dict[str, str]] | None) -> dict[str, Any]:
    """清单回写增量:没有变化就不带这个键,避免无谓覆盖 state。"""

    return {"todos": todos} if todos is not None else {}


def _tool_arguments(arguments: Any) -> str:
    """工具参数必须是合法 JSON 字符串:模型偶发输出坏 JSON 时回退成 {}。

    tool-service 会拒绝坏参数并回喂错误,但历史消息里若原样保留坏参数,
    Ollama/litellm 在下一轮 transform_request 里会用 json.loads 解析 assistant
    tool_calls 而直接抛 APIConnectionError,把可重试的工具错误变成模型调用中断。
    """
    if not isinstance(arguments, str) or not arguments.strip():
        return "{}"
    try:
        json.loads(arguments)
    except (TypeError, ValueError):
        return "{}"
    return arguments


def _assistant_tool_message(reply: ToolReplyPort) -> dict[str, Any]:
    """把模型的工具请求回填进消息历史(OpenAI 嵌套形状)。"""
    return {
        "role": "assistant",
        "content": reply.content or None,
        "tool_calls": [
            {
                "id": call.id,
                "type": "function",
                "function": {
                    "name": call.name,
                    "arguments": _tool_arguments(call.arguments),
                },
            }
            for call in reply.tool_calls
        ],
    }


def _tool_message(call_id: str, output: str) -> dict[str, Any]:
    return {"role": "tool", "tool_call_id": call_id, "content": output}
