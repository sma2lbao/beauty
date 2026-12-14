#!/usr/bin/env bash
# 兼容入口:本地数据库迁移实现见 scripts/migrate-local.mjs(底层 scripts/migrate-local.py)。
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec node "$ROOT/scripts/migrate-local.mjs" "$@"
