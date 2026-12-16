"""MCP 工具目录项 → 统一 ToolDescriptor 的转换与风险下限。"""

from __future__ import annotations

from typing import Any

from common.tools import ExecutorKind, ToolDescriptor, ToolKind, ToolRisk

#: MCP 工具目录端点(账号内启用的 MCP 连接聚合后的工具)
MCP_CATALOG_PATH = "/v1/internal/mcp/tools"
#: MCP 连接执行端点(连接 id 与工具名由 descriptor.connector 决定)
MCP_EXECUTE_PATH = "/v1/internal/mcp/connections/{connection_id}/execute"
#: MCP 工具在 descriptor.connector 里的固定 provider 值
MCP_PROVIDER = "mcp"


def mcp_risk(
    annotations: dict[str, Any],
    *,
    auto_approve: bool,
    preset_read_only: bool = False,
) -> ToolRisk:
    """MCP 工具在工具服务的风险下限(与 Host 的 annotations 语义同向)。

    Host 仍保有最终的风险分级与审批策略;tool-service 这里只给出不得低于的
    风险档:destructiveHint 压过一切,readOnlyHint/预设只读只读,其余未信任按最严。
    """

    if annotations.get("destructiveHint") is True:
        return ToolRisk.DESTRUCTIVE
    if annotations.get("readOnlyHint") is True or preset_read_only:
        return ToolRisk.READ
    return ToolRisk.WRITE if auto_approve else ToolRisk.DESTRUCTIVE


def mcp_descriptor(item: dict[str, Any]) -> ToolDescriptor | None:
    """把 connector-service 的 MCP 工具项转换成统一 ToolDescriptor。

    缺少连接 id / 工具名 / namespaced 名称的条目直接跳过(不可路由)。
    """

    name = str(item.get("name") or "").strip()
    connection_id = str(item.get("server_id") or "").strip()
    tool_name = str(item.get("tool_name") or "").strip()
    if not name or not connection_id or not tool_name:
        return None
    raw_schema = item.get("input_schema")
    raw_output = item.get("output_schema")
    annotations = item.get("annotations")
    if not isinstance(annotations, dict):
        annotations = {}
    server_name = str(item.get("server_name") or "").strip()
    description = str(item.get("description") or "").strip() or (
        f"MCP {server_name or connection_id} 工具 {tool_name}"
    )
    try:
        timeout = float(item.get("timeout_seconds") or 30.0)
    except (TypeError, ValueError):
        timeout = 30.0
    return ToolDescriptor(
        name=name,
        description=description,
        input_schema=raw_schema if isinstance(raw_schema, dict) else {},
        output_schema=raw_output if isinstance(raw_output, dict) else None,
        risk=mcp_risk(
            annotations,
            auto_approve=bool(item.get("auto_approve")),
            preset_read_only=bool(item.get("preset_read_only")),
        ),
        kind=ToolKind.FUNCTION,
        executor=ExecutorKind.CONNECTOR,
        timeout_seconds=timeout,
        connector={
            "provider": MCP_PROVIDER,
            "connection_id": connection_id,
            "tool_name": tool_name,
            "server_name": server_name,
        },
    )
