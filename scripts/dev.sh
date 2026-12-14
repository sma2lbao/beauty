#!/usr/bin/env bash
# 兼容入口:本地开发启动实现见 scripts/dev.mjs(Windows 原生与 POSIX 共用)。
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec node "$ROOT/scripts/dev.mjs" "$@"
