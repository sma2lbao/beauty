"""自动化管理面子包门面:保持既有导入路径,实现在同包拆分模块。"""

from agent_orchestrator.services.automations.actions import (
    _automation_run_config,
    archive_automation,
    list_occurrences,
    pause_automation,
    preview_trigger,
    resume_automation,
    run_now,
)
from agent_orchestrator.services.automations.crud import (
    create_automation,
    get_automation,
    list_automations,
    update_automation,
)
from agent_orchestrator.services.automations.manage_common import require_enabled
from agent_orchestrator.services.automations.triggers import (
    add_trigger,
    delete_trigger,
    rotate_trigger_token,
    update_trigger,
)

__all__ = [
    "_automation_run_config",
    "add_trigger",
    "archive_automation",
    "create_automation",
    "delete_trigger",
    "get_automation",
    "list_automations",
    "list_occurrences",
    "pause_automation",
    "preview_trigger",
    "require_enabled",
    "resume_automation",
    "rotate_trigger_token",
    "run_now",
    "update_automation",
    "update_trigger",
]
