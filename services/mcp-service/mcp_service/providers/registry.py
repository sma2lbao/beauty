"""显式 provider 注册；新增业务域只改这里，不改通用运行时。"""

from __future__ import annotations

from mcp_service.providers.blog import BlogProvider

PROVIDERS = (BlogProvider(),)
