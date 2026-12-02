"""运行/套件/用例的读取与分页。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from common.artifacts import ArtifactStore
from common.errors import AppError
from sqlalchemy.ext.asyncio import AsyncSession

from eval_service.core.errors import (
    CaseNotFoundError,
    ReportCorruptError,
    ReportMissingError,
    ReportStoreError,
    ReportStoreUnavailableError,
)
from eval_service.models import EvalCaseRun, EvalRun
from eval_service.repositories import (
    EvalCaseRunRepository,
    EvalRunRepository,
    EvalSuiteRunRepository,
    json_list,
    json_object,
)
from eval_service.schemas.evals import (
    EvalCasePageRead,
    EvalCaseRead,
    EvalIndexRead,
    EvalRunRead,
    EvalSuiteSummaryRead,
    EvalTotalsRead,
)

from .report import _dump


def run_to_read(run: EvalRun) -> EvalRunRead:
    suites = [
        EvalSuiteSummaryRead.model_validate(item)
        for item in json_list(run.suites_json)
        if isinstance(item, dict)
    ]
    return EvalRunRead(
        id=str(run.id),
        created_at=run.created_at,
        trigger=run.trigger,
        git_sha=run.git_sha,
        branch=run.branch,
        pr=run.pr,
        model=run.model,
        environment=run.environment,
        report_version=run.report_version,
        totals=EvalTotalsRead.model_validate(json_object(run.totals_json)),
        drift_count=run.drift_count,
        suites=suites,
        failed_cases=json_list(run.failed_cases_json),
        dataset_versions=json_object(run.dataset_versions_json),
    )


def _report_of(run: EvalRun) -> dict[str, Any]:
    try:
        report = json.loads(run.report_json)
    except ValueError:  # pragma: no cover - 只有写坏的行才会触发
        return {}
    return report if isinstance(report, dict) else {}


async def _report_payload(run: EvalRun, store: ArtifactStore | None) -> dict[str, Any]:
    """读完整报告:优先对象存储，旧行仍回落到内联 report_json。"""

    if not run.report_key:
        return _report_of(run)
    if store is None:
        raise ReportStoreUnavailableError(
            "eval.report_store_unavailable",
            "运行报告存放在对象存储，但当前实例未装配存储",
        )
    try:
        data = await store.get(run.report_key)
    except Exception as exc:  # noqa: BLE001 - 存储异常统一转成可读的上游错误
        raise ReportStoreError(
            "eval.report_store_error",
            f"读取运行报告失败:{exc}",
        ) from exc
    if data is None:
        raise ReportMissingError(
            "eval.report_missing",
            "运行报告对象已丢失或超过保留期",
        )
    try:
        report = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ReportCorruptError(
            "eval.report_invalid",
            "对象存储中的运行报告已损坏",
        ) from exc
    return report if isinstance(report, dict) else {}


async def load_index(
    session: AsyncSession,
    *,
    suite: str | None = None,
    status: str | None = None,
    branch: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> EvalIndexRead:
    runs = EvalRunRepository(session)
    rows = await runs.list_page(
        suite=suite,
        status=status,
        branch=branch,
        limit=limit,
        offset=offset,
    )
    return EvalIndexRead(
        version=1,
        generated_at=datetime.now(UTC),
        runs=[run_to_read(row) for row in rows],
    )


async def load_report(
    session: AsyncSession, run_id: str, *, store: ArtifactStore | None = None
) -> dict[str, Any]:
    report, _ = await load_report_download(session, run_id, store=store)
    return report


async def load_report_download(
    session: AsyncSession, run_id: str, *, store: ArtifactStore | None = None
) -> tuple[dict[str, Any], EvalRun]:
    """下载用:报告快照 + 运行行(取 report_key/report_size 供审计)。"""

    run = await EvalRunRepository(session).require(run_id)
    return await _report_payload(run, store), run


def report_bytes(report: dict[str, Any]) -> bytes:
    """报告下载的稳定字节序列；与入库序列化保持一致。"""

    return _dump(report).encode("utf-8")


async def load_run_summary(session: AsyncSession, run_id: str) -> EvalRunRead:
    """运行摘要:元数据 + 套件汇总，不含用例明细。"""

    return run_to_read(await EvalRunRepository(session).require(run_id))


async def load_case_page(
    session: AsyncSession,
    run_id: str,
    suite: str,
    *,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> EvalCasePageRead:
    await EvalRunRepository(session).require(run_id)
    await EvalSuiteRunRepository(session).get_for_run(run_id, suite) or _missing_suite(
        suite
    )
    repository = EvalCaseRunRepository(session)
    rows = await repository.list_page(
        run_id, suite, status=status, limit=limit, offset=offset
    )
    total = await repository.count_page(run_id, suite, status=status)
    return EvalCasePageRead(
        items=[_case_to_read(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


async def load_case_detail(
    session: AsyncSession, run_id: str, suite: str, case_id: str
) -> EvalCaseRead:
    """单个用例详情；case_id 含 ``/``，因此走查询参数而不是路径参数。"""

    await EvalRunRepository(session).require(run_id)
    await EvalSuiteRunRepository(session).get_for_run(run_id, suite) or _missing_suite(
        suite
    )
    row = await EvalCaseRunRepository(session).get_for_run(run_id, suite, case_id)
    if row is None:
        raise CaseNotFoundError(
            "eval.case_not_found",
            f"用例 {case_id} 不存在",
            details={"suite": suite, "case_id": case_id},
        )
    return _case_to_read(row)


def _missing_suite(suite: str) -> None:
    raise AppError(
        "eval.suite_not_found",
        f"套件 {suite} 不存在",
        details={"suite": suite},
    )


def _case_to_read(row: EvalCaseRun) -> EvalCaseRead:
    return EvalCaseRead(
        id=row.case_id,
        group=row.group,
        tags=json_list(row.tags_json),
        ok=row.ok,
        score=row.score,
        duration_ms=row.duration_ms,
        tokens=row.tokens,
        output=row.output,
        error=row.error,
        fields=json_object(row.fields_json),
        events=json_list(row.events_json),
        tool_calls=json_list(row.tool_calls_json),
        metrics=json_object(row.metrics_json),
        graders=json_list(row.graders_json),
        failures=json_list(row.failures_json),
        baseline_diff=json_list(row.baseline_diff_json),
    )
