"""评测运行/对比/基线的服务层入口。"""

from .baselines import (
    approve_baseline,
    baseline_to_read,
    get_baseline_payload,
    list_baselines,
)
from .compare import compare_runs
from .ingest import ingest_run
from .queries import (
    load_case_detail,
    load_case_page,
    load_index,
    load_report,
    load_report_download,
    load_run_summary,
    report_bytes,
    run_to_read,
)

__all__ = [
    "approve_baseline",
    "baseline_to_read",
    "compare_runs",
    "get_baseline_payload",
    "ingest_run",
    "list_baselines",
    "load_case_detail",
    "load_case_page",
    "load_index",
    "load_report",
    "load_report_download",
    "load_run_summary",
    "report_bytes",
    "run_to_read",
]
