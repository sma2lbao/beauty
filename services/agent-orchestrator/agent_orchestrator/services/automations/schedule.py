"""自动化调度时间计算:cron 校验、时区/DST、未来槽位预览。

croniter 对带时区 datetime 在 DST 回退日会给出两个 01:30(fold 两次),
在春季缺口会把 02:30 平移成 03:00。本模块改为在**本地 naive 墙钟**上迭代,
再按 ZoneInfo 归一:不存在的本地时刻跳过,重复的本地时刻只取较早的 UTC(契约 §3.2)。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from common.errors import AppError
from croniter import croniter


def _invalid(message: str) -> AppError:
    return AppError("automation.invalid_schedule", message)


def parse_timezone(name: str | None) -> ZoneInfo:
    value = (name or "UTC").strip() or "UTC"
    try:
        return ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise _invalid(f"未知时区:{value}") from exc


def as_utc(dt: datetime) -> datetime:
    """把输入/数据库读回的时间统一成 UTC aware(SQLite 读回可能是 naive)。"""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _local_candidate(candidate: datetime, tz: ZoneInfo) -> datetime | None:
    """本地 naive 墙钟 → UTC;不存在(DST 缺口)返回 None,歧义取较早的 fold=0。"""
    aware = candidate.replace(tzinfo=tz, fold=0)
    utc = aware.astimezone(UTC)
    back = utc.astimezone(tz).replace(tzinfo=None)
    if back != candidate:
        return None
    return utc


def validate_cron(expr: str, tz_name: str | None) -> ZoneInfo:
    """校验 5 段 cron、时区与前两次触发最小间隔 60 秒。"""
    tz = parse_timezone(tz_name)
    text = (expr or "").strip()
    if len(text.split()) != 5 or not croniter.is_valid(text):
        raise _invalid("cron 表达式非法(需要 5 段:分 时 日 月 周)")
    try:
        fires = _preview_local(text, tz, datetime(2026, 1, 1), 3)
    except Exception as exc:  # noqa: BLE001 - croniter 的异常统一转业务错误
        raise _invalid("cron 表达式无法计算触发时间") from exc
    if len(fires) >= 2 and (fires[1] - fires[0]).total_seconds() < 60:
        raise _invalid("cron 最小触发间隔为 60 秒")
    return tz


def _preview_local(
    expr: str, tz: ZoneInfo, local_start: datetime, count: int
) -> list[datetime]:
    iterator = croniter(expr, local_start)
    result: list[datetime] = []
    previous: datetime | None = None
    attempts = 0
    while len(result) < count and attempts < 200:
        attempts += 1
        candidate = iterator.get_next(datetime)
        if previous is not None and candidate <= previous:
            raise _invalid("cron 表达式无法推进")
        previous = candidate
        utc = _local_candidate(candidate, tz)
        if utc is None:
            continue
        result.append(utc.astimezone(tz))
    return result


def next_fire(expr: str, tz_name: str | None, after: datetime) -> datetime:
    """严格晚于 after(UTC) 的下一次触发时刻(UTC)。"""
    tz = parse_timezone(tz_name)
    moment = as_utc(after)
    local_after = moment.astimezone(tz).replace(tzinfo=None)
    iterator = croniter((expr or "").strip(), local_after)
    for _ in range(500):
        candidate = iterator.get_next(datetime)
        utc = _local_candidate(candidate, tz)
        if utc is None:
            continue
        if utc > moment:
            return utc
    raise _invalid("cron 表达式无法计算下一次触发时间")


def preview_cron(
    expr: str, tz_name: str | None, start: datetime, count: int = 5
) -> list[datetime]:
    moment = as_utc(start)
    result: list[datetime] = []
    cursor = moment
    for _ in range(count):
        cursor = next_fire(expr, tz_name, cursor)
        result.append(cursor)
    return result


def latest_fire_at_or_before(expr: str, tz_name: str | None, at: datetime) -> datetime:
    """不晚于 at(UTC) 的最近一次触发时刻(UTC),供 misfire=fire_once 取最新槽位。"""
    tz = parse_timezone(tz_name)
    moment = as_utc(at)
    local_at = moment.astimezone(tz).replace(tzinfo=None) + timedelta(microseconds=1)
    iterator = croniter((expr or "").strip(), local_at)
    for _ in range(500):
        candidate = iterator.get_prev(datetime)
        utc = _local_candidate(candidate, tz)
        if utc is None:
            continue
        if utc <= moment:
            return utc
    raise _invalid("cron 表达式无法计算最近一次触发时间")


def validate_once(run_at: datetime | None) -> datetime:
    if run_at is None:
        raise _invalid("once 触发器需要 run_at")
    try:
        return as_utc(run_at)
    except Exception as exc:  # noqa: BLE001
        raise _invalid("run_at 非法") from exc
