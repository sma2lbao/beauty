"""运行上报入库:幂等 upsert、套件/用例行与报告快照。"""

from __future__ import annotations

from collections import defaultdict
from typing import Any
from uuid import uuid4

from common.artifacts import ArtifactStore, build_artifact_key
from sqlalchemy.ext.asyncio import AsyncSession

from eval_service.models import EvalCaseRun, EvalRun, EvalSuiteRun
from eval_service.repositories import EvalBaselineRepository, EvalRunRepository
from eval_service.schemas.evals import EvalRunUpload

from .report import (
    _bad,
    _baseline_for_suite,
    _cases,
    _drifts_for,
    _dump,
    _failed_cases,
    _integer,
    _number,
    _suites,
    _summarized_report,
    _text,
    _totals,
)


async def ingest_run(
    session: AsyncSession,
    body: EvalRunUpload,
    *,
    store: ArtifactStore | None = None,
    inline_limit: int = 64 * 1024,
) -> EvalRun:
    """入库一次运行；相同 external_id 幂等返回已有记录。

    报告序列化后超过 ``inline_limit`` 且有存储时，原始报告转存对象存储，
    DB 只留不含用例明细的摘要；小报告仍内联，读路径对两者都透明。
    """

    runs = EvalRunRepository(session)
    if body.external_id:
        existing = await runs.find_external(body.external_id)
        if existing is not None:
            return existing

    report = dict(body.report)
    suites = _suites(report)
    approved = {
        record.suite: record
        for record in await EvalBaselineRepository(session).list_all()
    }

    suite_rows: list[EvalSuiteRun] = []
    case_rows: list[EvalCaseRun] = []
    suite_summaries: list[dict[str, Any]] = []
    failed_cases: list[dict[str, Any]] = []
    dataset_versions: dict[str, int | None] = {}
    all_drifts: list[dict[str, str]] = []
    total_cases = 0
    total_passed = 0
    total_tokens = 0
    total_duration = 0.0
    total_score = 0.0

    for suite in suites:
        name = str(suite.get("name", "")).strip()
        if not name:
            raise _bad("套件缺少 name")
        cases = _cases(suite)
        totals = _totals(cases)
        baseline = _baseline_for_suite(suite, body, approved)
        drifts = _drifts_for(suite, baseline)
        case_drifts: dict[str, list[dict[str, str]]] = defaultdict(list)
        for drift in drifts:
            case_drifts[drift["case"]].append(drift)
        suite["drift_count"] = len(drifts)
        for case in cases:
            case["baseline_diff"] = case_drifts.get(str(case.get("id", "")), [])

        dataset_version = suite.get("dataset_version")
        version = (
            int(dataset_version)
            if isinstance(dataset_version, int)
            and not isinstance(dataset_version, bool)
            else None
        )
        dataset_versions[name] = version
        failed_cases.extend(_failed_cases(name, cases))
        all_drifts.extend(drifts)
        total_cases += totals["cases"]
        total_passed += totals["passed"]
        total_tokens += totals["tokens"]
        total_duration += totals["duration_ms"]
        total_score += sum(_number(case.get("score")) for case in cases)

        summary = {
            "name": name,
            "dataset": suite.get("dataset"),
            "dataset_version": version,
            "totals": totals,
            "drift_count": len(drifts),
        }
        suite_summaries.append(summary)
        suite_rows.append(
            EvalSuiteRun(
                run_id="",  # 占位，run flush 后回填
                name=name,
                dataset=suite.get("dataset"),
                dataset_version=version,
                totals_json=_dump(totals),
                drifts_json=_dump(drifts),
                drift_count=len(drifts),
            )
        )
        for case in cases:
            case_id = str(case.get("id", "")).strip()
            if not case_id:
                raise _bad(f"套件 {name!r} 的用例缺少 id")
            case_rows.append(
                EvalCaseRun(
                    run_id="",
                    suite=name,
                    case_id=case_id,
                    group=str(case.get("group") or ""),
                    tags_json=_dump(case.get("tags") or []),
                    ok=bool(case.get("ok")),
                    score=_number(case.get("score")),
                    duration_ms=_number(case.get("duration_ms")),
                    tokens=_integer(case.get("tokens")),
                    output=_text(case.get("output")),
                    error=(_text(case.get("error")) or None),
                    fields_json=_dump(case.get("fields") or {}),
                    events_json=_dump(case.get("events") or []),
                    tool_calls_json=_dump(case.get("tool_calls") or []),
                    metrics_json=_dump(case.get("metrics") or {}),
                    graders_json=_dump(case.get("graders") or []),
                    failures_json=_dump(case.get("failures") or []),
                    baseline_diff_json=_dump(case.get("baseline_diff") or []),
                )
            )

    report["drifts"] = all_drifts
    report["totals"] = {
        "cases": total_cases,
        "passed": total_passed,
        "failed": total_cases - total_passed,
        "pass_rate": (round(total_passed / total_cases, 4) if total_cases else 0.0),
        "score": round(total_score / total_cases, 4) if total_cases else 0.0,
        "tokens": total_tokens,
        "duration_ms": round(total_duration, 2),
    }

    run_id = uuid4().hex
    report_json = _dump(report)
    report_size = len(report_json.encode("utf-8"))
    report_key: str | None = None
    if store is not None and report_size > inline_limit:
        report_key = build_artifact_key("eval-runs", run_id, suffix=".json")
        await store.put(
            report_key,
            report_json.encode("utf-8"),
            content_type="application/json",
        )
        # DB 留摘要：列表/详情头部仍可直接读，用例明细按需查表。
        report_json = _dump(_summarized_report(report))

    run = EvalRun(
        id=run_id,
        external_id=body.external_id,
        trigger=body.trigger,
        git_sha=body.git_sha,
        branch=body.branch,
        pr=body.pr,
        model=body.model,
        environment=body.environment,
        report_version=_integer(report.get("version"), 1),
        report_json=report_json,
        report_key=report_key,
        report_size=report_size,
        totals_json=_dump(report["totals"]),
        suites_json=_dump(suite_summaries),
        failed_cases_json=_dump(failed_cases),
        dataset_versions_json=_dump(dataset_versions),
        drifts_json=_dump(all_drifts),
        drift_count=len(all_drifts),
        failed_count=report["totals"]["failed"],
    )
    session.add(run)
    await session.flush()

    for row in suite_rows + case_rows:
        row.run_id = str(run.id)
        session.add(row)
    await session.flush()
    return run
