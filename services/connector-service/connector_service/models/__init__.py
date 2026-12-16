"""ORM 模型:import 本包即注册全部表(迁移与 create_all 都依赖这一点)。"""

from connector_service.models import (  # noqa: F401
    account_apps,
    connections,
    mcp,
    oauth,
)

__all__ = ["connections", "oauth", "account_apps", "mcp"]
