"""自动化模板校验与渲染(docs/contracts/automations.md §3.4/§9)。

占位符白名单:
- 固定名:automation.name / trigger.id / trigger.kind / occurrence.* /
  event.type / event.id / event.run_id / event.status / event.title /
  event.reason / events.count
- 事件载荷:payload.<key>(顶层标量或 JSON 文本,截断 2000 字)

只做一次正则替换,载荷里的 ``{{...}}`` 不会被二次展开。
"""

from __future__ import annotations

import json
import re
from typing import Any

from common.errors import AppError

_PLACEHOLDER = re.compile(r"\{\{\s*([a-zA-Z0-9_.-]+)\s*\}\}")
_PAYLOAD_RE = re.compile(r"^payload\.[A-Za-z0-9_-]{1,40}$")

_FIXED = {
    "automation.name",
    "trigger.id",
    "trigger.kind",
    "occurrence.id",
    "occurrence.scheduled_for",
    "occurrence.source",
    "event.type",
    "event.id",
    "event.run_id",
    "event.status",
    "event.title",
    "event.reason",
    "events.count",
}

_MAX_VALUE_CHARS = 2000


def _invalid(name: str) -> AppError:
    return AppError("automation.invalid_template", f"模板占位符非法:{{{{ {name} }}}}")


def validate_template(template: str) -> None:
    for match in _PLACEHOLDER.finditer(template):
        name = match.group(1)
        if name in _FIXED or _PAYLOAD_RE.match(name):
            continue
        raise _invalid(name)


def _stringify(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except Exception:  # noqa: BLE001 - 不可序列化时退化为 str
        return str(value)


def _clean(value: Any) -> str:
    text = _stringify(value)
    text = text[:_MAX_VALUE_CHARS]
    return text


def render_template(template: str, context: dict[str, Any]) -> str:
    validate_template(template)
    payload = context.get("payload") or {}
    fixed = context.get("fixed") or {}

    def repl(match: re.Match[str]) -> str:
        name = match.group(1)
        if name.startswith("payload."):
            return _clean(payload.get(name.removeprefix("payload.")))
        return _clean(fixed.get(name, ""))

    return _PLACEHOLDER.sub(repl, template)


def build_context(
    *,
    automation_name: str,
    trigger_id: str | None,
    trigger_kind: str,
    occurrence_id: str | None = None,
    scheduled_for: Any = None,
    event_id: str | None = None,
    event_type: str | None = None,
    source: str | None = None,
    payload: dict[str, Any] | None = None,
    event_count: int = 1,
) -> dict[str, Any]:
    payload = payload or {}
    fixed = {
        "automation.name": automation_name,
        "trigger.id": trigger_id or "",
        "trigger.kind": trigger_kind,
        "occurrence.id": occurrence_id or "",
        "occurrence.scheduled_for": (
            scheduled_for.isoformat() if scheduled_for is not None else ""
        ),
        "occurrence.source": source or trigger_kind,
        "event.type": event_type or "",
        "event.id": event_id or "",
        "event.run_id": payload.get("run_id", ""),
        "event.status": payload.get("status", ""),
        "event.title": payload.get("title", ""),
        "event.reason": payload.get("reason", payload.get("status_reason", "")),
        "events.count": event_count,
    }
    return {"fixed": fixed, "payload": payload}
