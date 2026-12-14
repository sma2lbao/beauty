#!/usr/bin/env bash
# 兼容入口:本地演示数据实现见 scripts/seed-local.mjs。
# 需要 account-service(:8001)、agent-orchestrator(:8002)、workspace-service(:8005) 已启动。
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec node "$ROOT/scripts/seed-local.mjs" "$@"
