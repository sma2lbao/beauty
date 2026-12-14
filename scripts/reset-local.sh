#!/usr/bin/env bash
# 兼容入口:本地数据重置实现见 scripts/reset-local.mjs。
# 用法:
#   scripts/reset-local.sh          # 交互确认
#   scripts/reset-local.sh --yes    # 不确认
#   scripts/reset-local.sh --force  # 服务仍在运行也强制删除(不推荐)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec node "$ROOT/scripts/reset-local.mjs" "$@"
