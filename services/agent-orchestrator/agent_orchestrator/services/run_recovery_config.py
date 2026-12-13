"""回退/重跑用的图配置:在常规 `_config` 上钉住起点 checkpoint。

从 `run_recovery` 拆出(单文件体量门禁):回退与普通执行共用同一套运行期依赖,
唯一差别是 configurable 里多一个 `checkpoint_id`。
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from agent_orchestrator.models.runs import Run
from agent_orchestrator.services.run_execution_approvals import _config


def build_rewind_config(
    run: Run,
    checkpoint_id: str,
    projector: object | None = None,
    step_projector: object | None = None,
    item_projector: object | None = None,
    tool_projector: object | None = None,
    *,
    reasoning_projector: object | None = None,
    session: AsyncSession | None = None,
) -> dict[str, object]:
    """在图配置上钉住起点 checkpoint(其余 configurable 与常规执行一致)。"""
    config = _config(  # type: ignore[arg-type]
        run,
        projector,
        step_projector,
        item_projector,
        tool_projector,
        reasoning_projector=reasoning_projector,
        session=session,
    )
    configurable = config.setdefault("configurable", {})
    configurable["checkpoint_id"] = checkpoint_id
    return config
