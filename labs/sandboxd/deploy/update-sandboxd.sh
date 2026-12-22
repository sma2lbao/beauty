#!/usr/bin/env bash
# Update sandboxd from a git ref without Docker-based deployment tooling.
#
# Flow: lock -> resolve ref -> sparse clone -> uv sync --frozen --no-dev
#       -> atomic symlink switch -> systemctl restart -> /healthz
#       -> rollback symlink + restart on failure.
set -Eeuo pipefail

REPO="${SANDBOXD_REPO:-https://github.com/sma2lbao/beauty.git}"
REF="${SANDBOXD_REF:-main}"
SUBDIR="${SANDBOXD_SRC_SUBDIR:-labs/sandboxd}"
ROOT="${SANDBOXD_ROOT:-/opt/sandboxd}"
SERVICE="${SANDBOXD_SERVICE:-sandboxd}"
HEALTH_URL="${SANDBOXD_HEALTH_URL:-http://127.0.0.1:8088/healthz}"
KEEP="${SANDBOXD_KEEP_RELEASES:-0}"
UV_BIN="${SANDBOXD_UV_BIN:-uv}"
RELEASES="$ROOT/releases"
CURRENT="$ROOT/current"
LOCK="${SANDBOXD_UPDATE_LOCK:-/run/lock/sandboxd-update.lock}"

export GIT_TERMINAL_PROMPT=0
export UV_CACHE_DIR="${UV_CACHE_DIR:-$ROOT/.uv-cache}"

log() { printf '[sandboxd-update] %s %s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$*"; }

mkdir -p "$RELEASES" "$(dirname "$LOCK")"
exec 9>"$LOCK"
flock -n 9 || { log "another update is running"; exit 0; }

remote_sha="$(git ls-remote "$REPO" "refs/heads/$REF" | awk 'NR==1{print $1}')"
if [ -z "$remote_sha" ]; then
  remote_sha="$(git ls-remote "$REPO" "refs/tags/$REF^{}" | awk 'NR==1{print $1}')"
fi
if [ -z "$remote_sha" ]; then
  log "cannot resolve ref '$REF' in $REPO"
  exit 1
fi

current_sha=""
if [ -f "$CURRENT/.sha" ]; then
  current_sha="$(cat "$CURRENT/.sha")"
fi
if [ "$remote_sha" = "$current_sha" ]; then
  exit 0
fi

log "updating ${current_sha:-<none>} -> $remote_sha"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

git clone --depth 1 --filter=blob:none --sparse --branch "$REF" "$REPO" "$tmp/repo" >/dev/null 2>&1
git -C "$tmp/repo" sparse-checkout set "$SUBDIR" >/dev/null 2>&1
sha="$(git -C "$tmp/repo" rev-parse HEAD)"
src="$tmp/repo/$SUBDIR"
[ -f "$src/pyproject.toml" ] || { log "source not found: $SUBDIR"; exit 1; }

rel="$RELEASES/$sha"
rm -rf "$rel"
mkdir -p "$rel"
cp -a "$src/." "$rel/"
(cd "$rel" && "$UV_BIN" sync --frozen --no-dev) >/dev/null
printf '%s\n' "$sha" > "$rel/.sha"

prev=""
if [ -L "$CURRENT" ]; then
  prev="$(readlink -f "$CURRENT" || true)"
fi
ln -sfn "$rel" "$CURRENT"

restart_and_check() {
  systemctl restart "$SERVICE" || return 1
  local i
  for i in $(seq 1 30); do
    if curl -fsS --max-time 2 "$HEALTH_URL" 2>/dev/null | grep -Eq '"status"[[:space:]]*:[[:space:]]*"ok"'; then
      return 0
    fi
    sleep 1
  done
  return 1
}

if restart_and_check; then
  log "updated to $sha"
else
  log "health check failed, rolling back"
  if [ -n "$prev" ] && [ -d "$prev" ]; then
    ln -sfn "$prev" "$CURRENT"
    systemctl restart "$SERVICE" || true
  fi
  exit 1
fi

if [ "$KEEP" -gt 0 ] 2>/dev/null; then
  current="$(readlink -f "$CURRENT")"
  ls -1dt "$RELEASES"/* 2>/dev/null | tail -n +"$((KEEP + 1))" | while read -r old; do
    [ "$old" = "$current" ] && continue
    rm -rf -- "$old"
  done
fi
