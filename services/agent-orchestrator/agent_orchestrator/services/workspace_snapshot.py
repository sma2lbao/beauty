"""会话工作区快照端口与 checkpoint 触发(orchestrator 侧)。

- 端口:prepare/collect 节点通过 GraphPorts.workspace 读工作区清单;
- checkpoint:run 边界调 workspace-service 打包当前 /workspace(失败只告警);
- 恢复由 workspace-service 在 ensure 新建/重建 runtime 时自动完成。
"""

from __future__ import annotations

from typing import Any

import structlog

from agent_orchestrator.context.sandbox_files import (
    SandboxWorkspaceFiles,
    scope_key_for,
)
from agent_orchestrator.models.runs import Run

logger = structlog.get_logger(__name__)


class _DelegatingWorkspacePort:
    """端口代理:装配(`configure`)在容器启动时发生,端口对象在 import 时创建。"""

    async def manifest(
        self, account_id: str, scope_key: str
    ) -> tuple[list[dict[str, Any]], bool] | None:
        files = _workspace_files
        if files is None:
            return None
        try:
            return await files.manifest(account_id, scope_key)
        except Exception as exc:  # noqa: BLE001 - 清单失败降级
            logger.warning(
                "workspace manifest failed",
                account_id=account_id,
                scope_key=scope_key,
                error=f"{type(exc).__name__}: {exc}",
            )
            return None

    async def read_bytes(
        self, account_id: str, scope_key: str, path: str
    ) -> bytes | None:
        files = _workspace_files
        if files is None:
            return None
        return await files.read_bytes(account_id, scope_key, path)

    async def ensure_repo(
        self,
        account_id: str,
        scope_key: str,
        repo_ref: dict[str, Any],
        workspace_id: str | None,
    ) -> dict[str, Any] | None:
        files = _workspace_files
        if files is None:
            return None
        return await files.ensure_repo(
            account_id,
            scope_key=scope_key,
            workspace_id=workspace_id,
            **repo_ref,
        )


_workspace_files: SandboxWorkspaceFiles | None = None
_port = _DelegatingWorkspacePort()


def configure(files: SandboxWorkspaceFiles | None) -> None:
    global _workspace_files
    _workspace_files = files


def reset() -> None:
    configure(None)


def port() -> _DelegatingWorkspacePort:
    return _port


def current_files() -> SandboxWorkspaceFiles | None:
    return _workspace_files


async def checkpoint(run: Run) -> dict[str, Any] | None:
    """best-effort checkpoint 当前 run 对应 scope 的沙箱工作区。"""
    files = _workspace_files
    if files is None:
        return None
    scope_key = scope_key_for(
        run.account_id,
        conversation_id=run.conversation_id,
        run_id=run.id,
    )
    result = await files.checkpoint(
        run.account_id,
        scope_key=scope_key,
        run_id=run.id,
        workspace_id=run.workspace_id,
    )
    if result is None:
        logger.warning("workspace snapshot checkpoint failed", run_id=run.id)
    return result
