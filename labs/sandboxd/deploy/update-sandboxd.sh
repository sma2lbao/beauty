#!/usr/bin/env bash
# Update sandboxd from a git ref without Docker-based deployment tooling.
#
# Flow: prerequisites -> lock -> resolve ref -> sparse clone -> build release
#       -> atomic symlink switch -> systemctl restart -> /healthz
#       -> rollback symlink + restart + /healthz on failure -> prune releases.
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

check_prerequisites() {
  local missing=0 cmd
  for cmd in git curl flock systemctl; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
      log "ERROR: missing required command: $cmd" >&2
      missing=1
    fi
  done
  if [ "${UV_BIN#*/}" != "$UV_BIN" ]; then
    if [ ! -x "$UV_BIN" ]; then
      log "ERROR: missing required command: uv (SANDBOXD_UV_BIN=$UV_BIN is not executable)" >&2
      missing=1
    fi
  elif ! command -v "$UV_BIN" >/dev/null 2>&1; then
    log "ERROR: missing required command: uv (set SANDBOXD_UV_BIN to an absolute path, e.g. /usr/local/bin/uv)" >&2
    missing=1
  fi
  if [ "$missing" -ne 0 ]; then
    exit 1
  fi
}

check_prerequisites
mkdir -p "$(dirname "$LOCK")"
exec 9>"$LOCK"
if ! flock -n 9; then
  log "skip: another update is already running (lock busy: $LOCK)"
  exit 0
fi
mkdir -p "$RELEASES"

resolve_remote_sha() {
  local sha
  if ! sha="$(git ls-remote "$REPO" "refs/heads/$REF" 2>/dev/null | awk 'NR==1{print $1}')"; then
    log "ERROR: git ls-remote failed for $REPO" >&2
    return 1
  fi
  if [ -z "$sha" ]; then
    if ! sha="$(git ls-remote "$REPO" "refs/tags/$REF^{}" 2>/dev/null | awk 'NR==1{print $1}')"; then
      log "ERROR: git ls-remote failed for $REPO" >&2
      return 1
    fi
  fi
  printf '%s\n' "$sha"
}

remote_sha="$(resolve_remote_sha)"
if [ -z "$remote_sha" ]; then
  log "ERROR: cannot resolve ref '$REF' in $REPO" >&2
  exit 1
fi

current_real=""
if [ -e "$CURRENT" ] || [ -L "$CURRENT" ]; then
  current_real="$(readlink -f "$CURRENT" 2>/dev/null || true)"
fi
prev=""
if [ -L "$CURRENT" ]; then
  prev="$(readlink -f "$CURRENT" 2>/dev/null || true)"
fi

current_sha=""
if [ -f "$CURRENT/.sha" ]; then
  current_sha="$(tr -d '[:space:]' < "$CURRENT/.sha")"
fi
if [ "$remote_sha" = "$current_sha" ]; then
  log "already up to date at $current_sha; nothing to do"
  exit 0
fi

log "updating ${current_sha:-<none>} -> $remote_sha"
tmp="$(mktemp -d)"
build_dir=""
cleanup_tmp() {
  rm -rf "$tmp"
  if [ -n "${build_dir:-}" ] && [ -d "$build_dir" ]; then
    rm -rf "$build_dir"
  fi
}
trap cleanup_tmp EXIT

if ! git clone --depth 1 --filter=blob:none --sparse --branch "$REF" "$REPO" "$tmp/repo" >/dev/null 2>&1; then
  log "ERROR: git clone failed for $REPO ($REF)" >&2
  exit 1
fi
git -C "$tmp/repo" sparse-checkout set "$SUBDIR" >/dev/null 2>&1
sha="$(git -C "$tmp/repo" rev-parse HEAD)"
src="$tmp/repo/$SUBDIR"
[ -f "$src/pyproject.toml" ] || { log "ERROR: source not found: $SUBDIR" >&2; exit 1; }

rel="$RELEASES/$sha"

is_protected_release() {
  local candidate="$1" candidate_real
  candidate_real="$(readlink -f "$candidate" 2>/dev/null || printf '%s' "$candidate")"
  if [ -n "$current_real" ] && [ "$candidate_real" = "$current_real" ]; then
    return 0
  fi
  if [ -n "$prev" ] && [ "$candidate_real" = "$prev" ]; then
    return 0
  fi
  return 1
}

if [ -e "$rel" ] || [ -L "$rel" ]; then
  if is_protected_release "$rel"; then
    log "ERROR: refusing to delete release $rel because it is current or the rollback candidate" >&2
    exit 1
  fi
fi

build_dir="$(mktemp -d "$RELEASES/.build.XXXXXX")"
chmod 755 "$build_dir"
cp -a "$src/." "$build_dir/"
if ! (cd "$build_dir" && "$UV_BIN" sync --frozen --no-dev) >/dev/null; then
  log "ERROR: uv sync failed for $sha" >&2
  exit 1
fi
printf '%s\n' "$sha" > "$build_dir/.sha"

if [ -e "$rel" ] || [ -L "$rel" ]; then
  if is_protected_release "$rel"; then
    log "ERROR: refusing to delete release $rel because it is current or the rollback candidate" >&2
    exit 1
  fi
  rm -rf -- "$rel"
fi
mv "$build_dir" "$rel"
build_dir=""

ln -sfn "$rel" "$CURRENT"

restart_and_check() {
  if ! systemctl restart "$SERVICE"; then
    log "ERROR: systemctl restart $SERVICE failed" >&2
    return 1
  fi
  local i
  for i in $(seq 1 30); do
    if curl -fsS --max-time 2 "$HEALTH_URL" 2>/dev/null | grep -E '"status"[[:space:]]*:[[:space:]]*"ok"' >/dev/null; then
      return 0
    fi
    sleep 1
  done
  log "ERROR: health check failed at $HEALTH_URL after 30 attempts" >&2
  return 1
}

if restart_and_check; then
  log "update succeeded: $sha"
else
  log "new release $sha failed health check; rolling back"
  if [ -n "$prev" ] && [ -d "$prev" ]; then
    log "rolling back to previous release: $prev"
    ln -sfn "$prev" "$CURRENT"
    if restart_and_check; then
      log "rollback succeeded: previous release $prev is healthy"
    else
      log "rollback failed: previous release $prev did not become healthy" >&2
    fi
  else
    log "rollback failed: no previous release available" >&2
  fi
  exit 1
fi

cleanup_old_releases() {
  if [ "$KEEP" -le 0 ]; then
    return 0
  fi
  if ! command -v docker >/dev/null 2>&1; then
    log "WARN: docker not available; skipping release cleanup" >&2
    return 0
  fi
  local ids sources=""
  if ! ids="$(docker ps -aq 2>/dev/null)"; then
    log "WARN: cannot query Docker containers; skipping release cleanup" >&2
    return 0
  fi
  if [ -n "$ids" ]; then
    # Container IDs are hex strings; word splitting is safe here.
    if ! sources="$(docker inspect --format '{{range .Mounts}}{{println .Source}}{{end}}' $ids 2>/dev/null)"; then
      log "WARN: cannot inspect Docker container mounts; skipping release cleanup" >&2
      return 0
    fi
  fi

  local current prev_rel old old_real src src_real src_candidate in_use idx=0
  current="$(readlink -f "$CURRENT" 2>/dev/null || true)"
  prev_rel="${prev:-}"
  local candidates
  candidates="$(ls -1dt "$RELEASES"/* 2>/dev/null || true)"
  if [ -z "$candidates" ]; then
    return 0
  fi

  while IFS= read -r old; do
    [ -n "$old" ] || continue
    [ -d "$old" ] || continue
    idx=$((idx + 1))
    old_real="$(readlink -f "$old" 2>/dev/null || printf '%s' "$old")"
    if { [ -n "$current" ] && [ "$old_real" = "$current" ]; } || \
       { [ -n "$prev_rel" ] && [ "$old_real" = "$prev_rel" ]; }; then
      log "keeping release $old (current or previous)"
      continue
    fi
    if [ "$idx" -le "$KEEP" ]; then
      continue
    fi
    in_use=0
    while IFS= read -r src; do
      [ -n "$src" ] || continue
      src_real="$(readlink -f "$src" 2>/dev/null || printf '%s' "$src")"
      for src_candidate in "$src" "$src_real"; do
        case "$src_candidate" in
          "$old"|"$old"/*|"$old_real"|"$old_real"/*)
            in_use=1
            break 2
            ;;
        esac
      done
    done <<EOF
$sources
EOF
    if [ "$in_use" -eq 1 ]; then
      log "keeping release $old (referenced by a Docker container mount)"
      continue
    fi
    log "removing old release $old (beyond KEEP=$KEEP)"
    if ! rm -rf -- "$old"; then
      log "WARN: failed to remove old release $old" >&2
    fi
  done <<EOF
$candidates
EOF
}

case "$KEEP" in
  ''|*[!0-9]*)
    log "WARN: invalid SANDBOXD_KEEP_RELEASES=$KEEP; skipping release cleanup" >&2
    ;;
  *)
    cleanup_old_releases
    ;;
esac
