#!/usr/bin/env bash
# deploy 用户 SSH 强制命令分发器（authorized_keys 的 command= 指向本脚本）。
# 只接受两种命令，其余一律拒绝：
#   release <tag> <compose_sha> <actor> <image>   → release.sh
#   sync-config <bundle_sha256> <actor>           → sync-config.sh（tar 走 stdin）
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REQ="${SSH_ORIGINAL_COMMAND:-}"
ACTION="$(printf '%s' "$REQ" | awk '{print $1}')"

case "$ACTION" in
  release) exec "$SCRIPT_DIR/release.sh" ;;
  sync-config) exec "$SCRIPT_DIR/sync-config.sh" ;;
  *)
    echo "deploy-gate: unsupported command" >&2
    exit 2
    ;;
esac
