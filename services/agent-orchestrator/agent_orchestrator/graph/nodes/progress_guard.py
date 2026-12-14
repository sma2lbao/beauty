"""execute 防空转辅助:进展工具判定与纠正提示。"""

from __future__ import annotations

from typing import Any

#: 连续无进展(只读/todo)时的纠正次数上限;耗尽后交 verify 判失败
MAX_PROGRESS_NUDGES = 2
_PROGRESS_TOOLS = frozenset({"write", "edit", "exec", "run_code", "job_start"})


def _schema_name(schema: Any) -> str:
    if not isinstance(schema, dict):
        return ""
    if "name" in schema:
        return str(schema.get("name") or "")
    fn = schema.get("function")
    return str(fn.get("name") or "") if isinstance(fn, dict) else ""


def _progress_record(record: Any) -> bool:
    """工具成功且产生工作区修改(todo_write/只读工具不算进展)。"""
    if not isinstance(record, dict):
        return False
    if record.get("paths"):
        return bool(record.get("ok", True))
    name = str(record.get("name") or "")
    if name in _PROGRESS_TOOLS:
        return bool(record.get("ok", True))
    return False


def _required_deliverables(state: Any) -> list[dict[str, Any]]:
    return [
        item
        for item in (state.get("expected_deliverables") or [])
        if isinstance(item, dict) and bool(item.get("required", True))
    ]


def _nudge_message(expected: list[dict[str, Any]]) -> str:
    lines = ["上一轮只更新了待办或只做了只读操作,没有修改工作区。"]
    lines.append(
        "不要继续调用 todo_write；请立即调用 write 写出以下文件(或用 exec 生成):"
    )
    for item in expected:
        marker = "必选" if item.get("required", True) else "可选"
        filename = item.get("filename") or "(未命名)"
        kind = item.get("kind") or "file"
        description = item.get("description") or ""
        lines.append(f"- {filename} | {kind} | {marker} | {description}")
    lines.append("无法完成时也要先在下一轮用工具产出文件,而不是只在结尾提问。")
    return "\n".join(lines)
