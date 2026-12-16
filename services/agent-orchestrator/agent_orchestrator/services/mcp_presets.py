"""内置 MCP 预设的 Host 侧只读前缀策略。

预设清单与一键创建已归 connector-service(`connector_service/mcp/presets.py`);
Host 只需要按 URL 识别内置预设并应用只读工具名前缀做风险分级。
"""

from __future__ import annotations

from dataclasses import dataclass

NOTION_MCP_URL = "https://mcp.notion.com/mcp"


@dataclass(frozen=True)
class MCPPreset:
    key: str
    url: str
    #: 只读工具名前缀:命中即按 READ 处理(server 未声明 readOnlyHint 时的兜底)
    read_prefixes: tuple[str, ...] = ()


PRESETS: tuple[MCPPreset, ...] = (
    MCPPreset(
        key="notion",
        url=NOTION_MCP_URL,
        read_prefixes=(
            "notion-search",
            "notion-fetch",
            "notion-list-",
            "notion-get-",
            "notion-query-",
            "notion-read-",
            "notion-view-",
            "notion-download-",
            "notion-wait-",
            "notion-calendar-list-",
        ),
    ),
)


def _normalize_url(url: str | None) -> str:
    return (url or "").strip().rstrip("/")


def preset_for_url(url: str | None) -> MCPPreset | None:
    """按连接地址反查内置预设;忽略末尾斜杠与首尾空白。"""
    normalized = _normalize_url(url)
    if not normalized:
        return None
    for preset in PRESETS:
        if _normalize_url(preset.url) == normalized:
            return preset
    return None
