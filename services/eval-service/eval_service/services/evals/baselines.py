"""已批准基线的读写与元数据统计。"""

from __future__ import annotations

import json
from typing import Any

from common.errors import AppError
from sqlalchemy.ext.asyncio import AsyncSession

from eval_service.models import EvalBaseline
from eval_service.repositories import EvalBaselineRepository
from eval_service.schemas.evals import EvalBaselineRead

from .report import _bad, _dump


async def approve_baseline(
    session: AsyncSession,
    suite: str,
    *,
    payload: dict[str, Any],
    dataset_version: int | None,
    evaluator_version: str,
    git_sha: str,
    approved_by: str,
) -> EvalBaseline:
    return await EvalBaselineRepository(session).upsert(
        suite=suite,
        payload_json=_dump(payload),
        dataset_version=dataset_version,
        evaluator_version=evaluator_version,
        git_sha=git_sha,
        approved_by=approved_by,
    )


async def list_baselines(session: AsyncSession) -> list[EvalBaselineRead]:
    records = await EvalBaselineRepository(session).list_all()
    return [baseline_to_read(record) for record in records]


async def get_baseline_payload(session: AsyncSession, suite: str) -> dict[str, Any]:
    record = await EvalBaselineRepository(session).get_by_suite(suite)
    if record is None:
        raise AppError(
            "eval.baseline_not_found",
            f"套件 {suite} 还没有已批准基线",
            details={"suite": suite},
        )
    try:
        payload = json.loads(record.payload_json)
    except ValueError as exc:  # pragma: no cover - 只有写坏的行才会触发
        raise _bad("基线内容损坏") from exc
    return payload if isinstance(payload, dict) else {}


def baseline_to_read(record: EvalBaseline) -> EvalBaselineRead:
    """基线元数据 + 用例统计；统计从 payload 现算，避免多一份会漂移的列。"""

    case_count, passed = _baseline_counts(record.payload_json)
    return EvalBaselineRead(
        suite=record.suite,
        dataset_version=record.dataset_version,
        evaluator_version=record.evaluator_version,
        git_sha=record.git_sha,
        approved_by=record.approved_by,
        approved_at=record.approved_at,
        case_count=case_count,
        passed=passed,
    )


def _baseline_counts(payload_json: str) -> tuple[int, int]:
    try:
        payload = json.loads(payload_json)
    except ValueError:  # pragma: no cover - 只有写坏的行才会触发
        return 0, 0
    suites = payload.get("suites") if isinstance(payload, dict) else None
    if not isinstance(suites, list):
        return 0, 0
    cases: list[dict[str, Any]] = []
    for suite in suites:
        if not isinstance(suite, dict):
            continue
        raw = suite.get("cases")
        if isinstance(raw, dict):
            cases.extend(item for item in raw.values() if isinstance(item, dict))
        elif isinstance(raw, list):
            cases.extend(item for item in raw if isinstance(item, dict))
    return len(cases), sum(1 for case in cases if bool(case.get("ok")))
