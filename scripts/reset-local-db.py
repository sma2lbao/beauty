"""重置本地 compose Postgres 的 8 个服务库(drop 后重建,不动实例本身)。

由 scripts/reset-local.mjs 在共享 venv 下调用;连不上 Postgres 或缺 asyncpg 时
跳过并返回 0,不阻塞后面的文件清理。
"""

from __future__ import annotations

import asyncio
import sys

try:
    import asyncpg
except ImportError:
    print("ℹ️  共享 venv 缺少 asyncpg,跳过 Postgres 重置", file=sys.stderr)
    raise SystemExit(0) from None

DATABASES = (
    "beauty_account",
    "beauty_agent",
    "beauty_connector",
    "beauty_knowledge",
    "beauty_workspace",
    "beauty_tool",
    "beauty_eval",
    "beauty_blog",
)
ADMIN_URL = "postgresql://beauty:beauty@localhost:5432/beauty"


async def reset() -> int:
    try:
        conn = await asyncpg.connect(ADMIN_URL, timeout=3)
    except (OSError, TimeoutError, asyncpg.PostgresError) as exc:
        print(f"ℹ️  本地 Postgres 未就绪({exc!r}),跳过 Postgres 重置", file=sys.stderr)
        return 0
    try:
        for name in DATABASES:
            await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
            await conn.execute(f'CREATE DATABASE "{name}" OWNER beauty')
            print(f"  已重置 Postgres 库 {name}")
    finally:
        await conn.close()
    return 0


raise SystemExit(asyncio.run(reset()))
