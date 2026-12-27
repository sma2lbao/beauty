"""工作区基线(prepare)与变更收集(collect)节点。

- prepare:进入 plan 前确保仓库已检出,并采样沙箱 /workspace 清单作为基线;
  检出结果写入 state.repo_checkout,供 plan/verify 判断真实验收位置;
  恢复好的旧文件包含在基线里,不会被当成本轮新增交付物;
- collect:execute 之后、verify 之前重新采样并和基线 diff,得到本轮变更;
  verify 据此检查预期交付物,交付阶段据此回收 artifact。
"""

from __future__ import annotations

from typing import Any

from agent_orchestrator.graph.repo_context import normalize_repo_checkout
from agent_orchestrator.graph.runtime import runtime_from_config
from agent_orchestrator.graph.state import RunGraphState
from agent_orchestrator.graph.workspace_changes import diff_manifests


def _scope_key(state: RunGraphState) -> str:
    """与 context/sandbox_files.scope_key_for 同规则:对话 > run > 账号。"""
    conversation_id = state.get("conversation_id")
    if conversation_id:
        return f"conversation:{conversation_id}"
    run_id = state.get("run_id")
    if run_id:
        return f"run:{run_id}"
    return f"account:{state.get('account_id', '')}"


def make_prepare_node():
    async def prepare_node(state: RunGraphState, config=None) -> dict[str, Any]:
        if state.get("workspace_snapshot_available") is not None:
            return {}
        runtime = runtime_from_config(config)
        account_id = str(state.get("account_id") or "")
        repo_ref = state.get("repo_ref")
        update: dict[str, Any] = {}
        if repo_ref:
            repo = await runtime.ports.workspace.ensure_repo(
                account_id, _scope_key(state), repo_ref, state.get("workspace_id")
            )
            if repo is None:
                raise RuntimeError("workspace repo checkout unavailable")
            update["repo_checkout"] = normalize_repo_checkout(repo_ref, repo)
        manifest = await runtime.ports.workspace.manifest(account_id, _scope_key(state))
        if manifest is None:
            return {
                **update,
                "workspace_snapshot_available": False,
                "workspace_baseline": [],
                "workspace_snapshot_error": "snapshot_manifest_unavailable",
            }
        entries, truncated = manifest
        return {
            **update,
            "workspace_snapshot_available": True,
            "workspace_baseline": entries,
            "workspace_snapshot_truncated": truncated,
            "workspace_snapshot_error": None,
        }

    return prepare_node


def make_collect_node():
    async def collect_node(state: RunGraphState, config=None) -> dict[str, Any]:
        if not state.get("workspace_snapshot_available"):
            return {}
        runtime = runtime_from_config(config)
        account_id = str(state.get("account_id") or "")
        manifest = await runtime.ports.workspace.manifest(account_id, _scope_key(state))
        if manifest is None:
            return {
                "workspace_changes": None,
                "workspace_snapshot_error": "snapshot_manifest_unavailable",
            }
        entries, truncated = manifest
        changes = diff_manifests(
            state.get("workspace_baseline") or [],
            entries,
            expected_deliverables=state.get("expected_deliverables") or [],
        )
        return {
            "workspace_changes": changes,
            "workspace_snapshot_truncated": truncated,
            "workspace_snapshot_error": None,
        }

    return collect_node
