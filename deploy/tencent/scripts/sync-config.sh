#!/usr/bin/env bash
# CI 推送部署配置的唯一入口（由 deploy-gate.sh 分发，经 SSH 强制命令调用）。
# 调用方式：
#   SSH_ORIGINAL_COMMAND="sync-config <bundle_sha256> <actor>"  stdin=<tar 包>
# 只接受固定白名单路径：docker-compose.cvm.yml、env.manifest、env.enc/**.env、alloy/config.alloy；
# 发布脚本（scripts/*.sh）不在白名单内，仍由人工同步。
set -Eeuo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT="${BEAUTY_DEPLOY_ROOT:-/srv/beauty/deploy/tencent}"
LOG="${BEAUTY_RELEASE_LOG:-/srv/beauty/releases.log}"
MAX_BUNDLE_BYTES=$((5 * 1024 * 1024))

fail() {
  echo "sync-config: $*" >&2
  exit 2
}
log() {
  printf '%s\t%s\n' "$(date -Is)" "$*" >>"$LOG" 2>/dev/null || true
}

REQ="${SSH_ORIGINAL_COMMAND:-}"
[ -n "$REQ" ] || fail "missing SSH_ORIGINAL_COMMAND"
read -r ACTION WANT_SHA ACTOR EXTRA <<<"$REQ" || true
[ "$ACTION" = "sync-config" ] || fail "unsupported command: ${ACTION:-<empty>}"
[ -z "${EXTRA:-}" ] || fail "unexpected arguments"
[[ "$WANT_SHA" =~ ^[0-9a-f]{64}$ ]] || fail "invalid bundle sha"
[[ "$ACTOR" =~ ^[][A-Za-z0-9_.@-]{1,40}$ ]] || fail "invalid actor"
[ -d "$ROOT" ] || fail "deploy root not found: $ROOT"

# 与 release.sh 共用同一把锁：同步与发布不能并发。
exec 9>"$ROOT/.deploy.lock"
flock -n 9 || fail "another deploy is running"

TMP="$(mktemp -d "$ROOT/.sync-config.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
BUNDLE="$TMP/bundle.tar"

# 限制体积，避免无界写入。
head -c "$((MAX_BUNDLE_BYTES + 1))" >"$BUNDLE" || fail "failed to read bundle"
SIZE="$(wc -c <"$BUNDLE" | tr -d ' ')"
[ "$SIZE" -gt 0 ] || fail "empty bundle"
[ "$SIZE" -le "$MAX_BUNDLE_BYTES" ] || fail "bundle too large: $SIZE bytes"

GOT_SHA="$(sha256sum "$BUNDLE" | awk '{print $1}')"
[ "$GOT_SHA" = "$WANT_SHA" ] || fail "sha mismatch (got=$GOT_SHA want=$WANT_SHA)"

# 条目白名单：只允许普通文件与目录，拒绝符号链接/硬链接/设备等。
LIST="$TMP/entries.txt"
LC_ALL=C tar -tf "$BUNDLE" >"$LIST" || fail "invalid tar"
[ -s "$LIST" ] || fail "empty bundle"
DETAIL="$TMP/entries.verbose"
LC_ALL=C tar -tvf "$BUNDLE" >"$DETAIL" || fail "invalid tar"
if grep -qv '^[-d]' "$DETAIL"; then
  fail "bundle contains non-regular entries"
fi
while IFS= read -r name; do
  case "$name" in
    docker-compose.cvm.yml | env.manifest | alloy/config.alloy) ;;
    alloy/) ;;
    env.enc/ | env.enc/hosts/ | env.enc/services/) ;;
    env.enc/*)
      [[ "$name" =~ ^env\.enc/(hosts/|services/)?[A-Za-z0-9._-]+\.env$ ]] \
        || fail "disallowed path: $name"
      ;;
    *) fail "disallowed path: $name" ;;
  esac
done <"$LIST"

STAGE="$TMP/stage"
mkdir -p "$STAGE"
tar -xf "$BUNDLE" -C "$STAGE" || fail "extract failed"
if [ -n "$(find "$STAGE" -mindepth 1 ! -type f ! -type d -print -quit)" ]; then
  fail "bundle contains non-regular files"
fi
if [ -n "$(find "$STAGE" -mindepth 1 -type f -links +1 -print -quit)" ]; then
  fail "bundle contains hard links"
fi
for required in docker-compose.cvm.yml env.manifest env.enc/platform.env env.enc/migrate.env alloy/config.alloy; do
  [ -f "$STAGE/$required" ] || fail "missing required file: $required"
done

# env.enc 保持密文，且仅部署用户可读。
find "$STAGE/env.enc" -type d -exec chmod 700 {} +
find "$STAGE/env.enc" -type f -exec chmod 600 {} +

CHANGED=0

replace_file() {
  local rel="$1"
  if ! cmp -s "$STAGE/$rel" "$ROOT/$rel"; then
    install -m 0644 "$STAGE/$rel" "$ROOT/$rel.tmp"
    mv -f "$ROOT/$rel.tmp" "$ROOT/$rel"
    CHANGED=1
    echo "sync-config: updated $rel"
  fi
}
replace_file docker-compose.cvm.yml
replace_file env.manifest
mkdir -p "$ROOT/alloy"
replace_file alloy/config.alloy

if [ -d "$ROOT/env.enc" ] && diff -rq "$ROOT/env.enc" "$STAGE/env.enc" >/dev/null 2>&1; then
  :
else
  rm -rf "$ROOT/env.enc.next" "$ROOT/env.enc.prev"
  cp -a "$STAGE/env.enc" "$ROOT/env.enc.next"
  if [ -d "$ROOT/env.enc" ]; then mv "$ROOT/env.enc" "$ROOT/env.enc.prev"; fi
  mv "$ROOT/env.enc.next" "$ROOT/env.enc"
  rm -rf "$ROOT/env.enc.prev"
  CHANGED=1
  echo "sync-config: updated env.enc"
fi

FILES="$(wc -l <"$LIST" | tr -d ' ')"
echo "sync-config ok sha=${GOT_SHA} actor=${ACTOR} changed=${CHANGED} files=${FILES}"
log "sync-config ok sha=${GOT_SHA} actor=${ACTOR} changed=${CHANGED} files=${FILES}"
