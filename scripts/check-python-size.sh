#!/usr/bin/env bash
# 兼容入口:Python 体量 ratchet 实现见 scripts/check-python-size.mjs。
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec node "$ROOT/scripts/check-python-size.mjs" "$@"
