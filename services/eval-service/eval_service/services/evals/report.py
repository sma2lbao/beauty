"""报告归一化与基线漂移计算:纯函数,不做数据库写入。"""

from __future__ import annotations

import json
from typing import Any

from common.errors import AppError
from evalkit.baseline import compare

from eval_service.models import EvalBaseline
from eval_service.schemas.evals import EvalRunUpload


class BadReportError(AppError):
    """上报的报告结构不合法。"""

    status = 400


def _bad(message: str) -> BadReportError:
    return BadReportError("eval.report_invalid", message)


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _number(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return float(value)


def _integer(value: Any, default: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return int(value)


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    return _dump(value)


def _suites(report: dict[str, Any]) -> list[dict[str, Any]]:
    raw = report.get("suites")
    if not isinstance(raw, list):
        raise _bad("report.suites 必须是数组")
    suites = [suite for suite in raw if isinstance(suite, dict)]
    if len(suites) != len(raw):
        raise _bad("report.suites 中存在非对象项")
    if not suites:
        raise _bad("report.suites 不能为空")
    return suites


def _cases(suite: dict[str, Any]) -> list[dict[str, Any]]:
    raw = suite.get("cases")
    if not isinstance(raw, list):
        raise _bad(f"套件 {suite.get('name')!r} 的 cases 必须是数组")
    cases = [case for case in raw if isinstance(case, dict)]
    if len(cases) != len(raw):
        raise _bad(f"套件 {suite.get('name')!r} 的 cases 中存在非对象项")
    return cases


def _totals(cases: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(cases)
    passed = sum(1 for case in cases if bool(case.get("ok")))
    score = sum(_number(case.get("score")) for case in cases) / total if total else 0.0
    return {
        "cases": total,
        "passed": passed,
        "failed": total - passed,
        "pass_rate": round(passed / total, 4) if total else 0.0,
        "score": round(score, 4),
        "tokens": sum(_integer(case.get("tokens")) for case in cases),
        "duration_ms": round(
            sum(_number(case.get("duration_ms")) for case in cases), 2
        ),
    }


def _failed_cases(suite_name: str, cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    failed: list[dict[str, Any]] = []
    for case in cases:
        if bool(case.get("ok")):
            continue
        failures = case.get("failures")
        messages = (
            [str(item) for item in failures] if isinstance(failures, list) else []
        )
        if not messages and case.get("error"):
            messages = [f"执行错误:{case['error']}"]
        failed.append(
            {
                "suite": suite_name,
                "case_id": str(case.get("id", "")),
                "failures": messages,
            }
        )
    return failed


def _baseline_for_suite(
    suite: dict[str, Any], body: EvalRunUpload, approved: dict[str, EvalBaseline]
) -> dict[str, Any] | None:
    name = str(suite.get("name", ""))
    payload = body.baselines.get(name)
    if payload is None:
        record = approved.get(name)
        if record is not None:
            try:
                payload = json.loads(record.payload_json)
            except ValueError:
                payload = None
    if payload is None:
        return None
    # 只比较当前套件；基线文件按套件拆分，避免把兄弟套件误报成 suite_removed。
    filtered = {
        **payload,
        "suites": [
            item
            for item in payload.get("suites", [])
            if isinstance(item, dict) and item.get("name") == name
        ],
    }
    if not filtered["suites"]:
        return None
    return filtered


def _drifts_for(
    suite: dict[str, Any], baseline: dict[str, Any] | None
) -> list[dict[str, str]]:
    if baseline is None:
        return []
    mini = {
        "version": 1,
        "generated_at": "",
        "totals": {},
        "suites": [suite],
    }
    try:
        return [drift.to_dict() for drift in compare(mini, baseline)]
    except Exception as exc:  # noqa: BLE001 - 基线结构错误要变成 400,而非 500
        raise BadReportError(
            "eval.baseline_invalid",
            f"基线结构不合法:{exc}",
        ) from exc


def _summarized_report(report: dict[str, Any]) -> dict[str, Any]:
    """去掉用例明细的报告摘要；完整内容在对象存储里。"""

    suites: list[dict[str, Any]] = []
    for suite in _suites(report):
        cases = _cases(suite)
        summarized = {key: value for key, value in suite.items() if key != "cases"}
        summarized["case_count"] = len(cases)
        suites.append(summarized)
    return {**report, "suites": suites}
