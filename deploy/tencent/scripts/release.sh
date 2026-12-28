#!/usr/bin/env bash
# 线上唯一发布入口。设计见 docs/operations/github-cd.md §6.3 与 docs/operations/cd-env-management.md。
#
# 调用方式：
#   - CI 经 SSH 强制命令：SSH_ORIGINAL_COMMAND="release <tag> <compose_sha> <actor> <image>"
#   - 人工兜底：./release.sh <tag> [compose_sha] [actor] [image]（省略 image 时沿用 release.env）
#
# 纪律：只接受 TCR 里已存在的 tag；镜像地址以 CI 为单一真源；迁移只前滚；失败自动回滚到上一个发布。
set -Eeuo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT="${BEAUTY_DEPLOY_ROOT:-/srv/beauty/deploy/tencent}"
LOG="${BEAUTY_RELEASE_LOG:-/srv/beauty/releases.log}"
cd "$ROOT"

REQ="${SSH_ORIGINAL_COMMAND:-}"
if [ -n "$REQ" ]; then
  ACTION="$(printf '%s' "$REQ" | awk '{print $1}')"
  TAG="$(printf '%s' "$REQ" | awk '{print $2}')"
  WANT_COMPOSE_SHA="$(printf '%s' "$REQ" | awk '{print $3}')"
  ACTOR="$(printf '%s' "$REQ" | awk '{print $4}')"
  IMAGE="$(printf '%s' "$REQ" | awk '{print $5}')"
else
  ACTION="release"
  TAG="${1:-}"
  WANT_COMPOSE_SHA="${2:-}"
  ACTOR="${3:-manual}"
  IMAGE="${4:-}"
fi
ACTOR="${ACTOR:-manual}"
[ -n "$IMAGE" ] || IMAGE="$(sed -n 's/^IMAGE=//p' release.env 2>/dev/null | head -1 || true)"

log() { printf '%s\t%s\n' "$(date -Is)" "$*" >>"$LOG"; }
fail() { echo "release: $*" >&2; exit 2; }

[ "$ACTION" = "release" ] || fail "unsupported command: $ACTION"
[[ "$TAG" =~ ^[0-9a-f]{7,40}$ ]] || fail "invalid tag: $TAG"
[[ "$ACTOR" =~ ^[][A-Za-z0-9_.@-]{1,40}$ ]] || fail "invalid actor: $ACTOR"
# 镜像地址 = registry/namespace/repo（不含 tag/摘要）；端口/摘要不在本设计内。
[[ "$IMAGE" =~ ^[a-z0-9][a-z0-9._/-]*[a-z0-9]$ ]] && [ "${IMAGE#*/}" != "$IMAGE" ] \
  || fail "invalid image: '$IMAGE'（应由 CI 传入，如 krccr.ccs.tencentyun.com/beauty/python-service）"
case "$IMAGE" in *//* | *..* | *:*) fail "invalid image: '$IMAGE'";; esac

# 先拿锁：下面的 SOPS 渲染与 env 校验都改/读 env/，不能并发。
command -v flock >/dev/null 2>&1 || fail "flock not found (install util-linux)"
exec 9>"$ROOT/.deploy.lock"
flock -n 9 || fail "another release is running"

# SOPS 配置源（可选）：env.enc/ 存在时先渲染 env/；失败 fail closed，保留上一份。
if [ -d "$ROOT/env.enc" ]; then
  [ -x "$SCRIPT_DIR/env-bootstrap.sh" ] || fail "env.enc 存在但缺少 scripts/env-bootstrap.sh"
  if [ "${BEAUTY_ENV_BOOTSTRAP:-1}" = "1" ]; then
    "$SCRIPT_DIR/env-bootstrap.sh" --provider sops --out "$ROOT" \
      || fail "SOPS env bootstrap 失败（保留上一份 env/；检查 age key 与 sops）"
  else
    echo "release: WARN BEAUTY_ENV_BOOTSTRAP=0，跳过 SOPS 渲染，使用现有 env/" >&2
  fi
fi

# P1 分层配置：env/platform.env + env/services/*.env + env/hosts/node.env。
[ -f docker-compose.cvm.yml ] || fail "missing docker-compose.cvm.yml"
ENV_FILES=(env/platform.env env/migrate.env env/hosts/node.env env/services/*.env)
# 日志外送凭据可选：在 env.enc 里存在时才纳入审计与 change-me 检查。
if [ -f env/alloy.env ]; then
  ENV_FILES+=(env/alloy.env)
fi
for f in "${ENV_FILES[@]}"; do
  [ -f "$f" ] || fail "missing ${f}（先跑 scripts/split-deploy-env.sh）"
done
if grep -qi 'change-me' "${ENV_FILES[@]}"; then
  fail "env/ 里仍有 change-me 占位值"
fi
[ -x "$SCRIPT_DIR/env-audit.sh" ] && [ -f "$ROOT/env.manifest" ] \
  || fail "missing scripts/env-audit.sh or env.manifest（首次升级需与 compose 一并拷到服务器）"
# 变量归属/必填校验：拼错前缀会被 pydantic 静默忽略，必须在发布前拦住。
"$SCRIPT_DIR/env-audit.sh" "$ROOT/env.manifest" "${ENV_FILES[@]}" \
  || fail "环境变量审计未通过：按上方 FAIL 修正 env/ 分层（拼错前缀会被服务静默忽略）"
ENV_SHA="$(cat "${ENV_FILES[@]}" | sha256sum | awk '{print $1}' | cut -c1-12)"

# 拉镜像前的磁盘预检：镜像约 1.2GB，解压后峰值更高，留 3GB 余量。
DF_TARGET=/var/lib/docker
[ -d "$DF_TARGET" ] || DF_TARGET=/
AVAIL_KB="$(df -Pk "$DF_TARGET" | awk 'NR==2 {print $4}')"
[ "${AVAIL_KB:-0}" -ge 3145728 ] || fail "not enough disk for image pull (<3GB free on $DF_TARGET)"

# 多 --env-file 需要 docker compose >= 2.24（服务器实测 v5.x，仍按数值校验）。
COMPOSE_RAW="$(docker compose version --short 2>/dev/null || true)"
COMPOSE_VERSION="${COMPOSE_RAW#v}"
MAJOR="${COMPOSE_VERSION%%.*}"
REST="${COMPOSE_VERSION#*.}"
MINOR="${REST%%.*}"
if ! [[ "$MAJOR" =~ ^[0-9]+$ && "$MINOR" =~ ^[0-9]+$ ]]; then
  fail "cannot parse docker compose version: '$COMPOSE_RAW'"
fi
if [ "$MAJOR" -lt 2 ] || { [ "$MAJOR" -eq 2 ] && [ "$MINOR" -lt 24 ]; }; then
  fail "docker compose >= 2.24 required (multiple --env-file), got $COMPOSE_RAW"
fi

# env/ 存业务配置（只读），release.env 存发布标识（本脚本原子写：IMAGE/TAG）。
COMPOSE=(docker compose -f docker-compose.cvm.yml --env-file env/platform.env --env-file release.env)
# 日志外送（可选）：env/alloy.env 存在才启用 logs profile（SOPS 渲染产物，见
# docs/operations/grafana-cloud-logs.md）。没有凭据时 Alloy 不参与 up --wait，
# 避免一个崩溃循环的采集器把发布判成失败。
COMPOSE_RUN=("${COMPOSE[@]}")
if [ -f env/alloy.env ]; then
  COMPOSE_RUN+=(--profile logs)
fi
PREV_IMAGE="$(sed -n 's/^IMAGE=//p' release.env 2>/dev/null | head -1 || true)"
PREV_TAG="$(sed -n 's/^TAG=//p' release.env 2>/dev/null | head -1 || true)"
API_HOST="$(sed -n 's/^API_HOST=//p' env/platform.env | head -1)"
[ -n "$API_HOST" ] || fail "API_HOST missing in env/platform.env"

COMPOSE_SHA="$(sha256sum docker-compose.cvm.yml | awk '{print $1}')"
if [ -n "$WANT_COMPOSE_SHA" ] && [ "$WANT_COMPOSE_SHA" != "$COMPOSE_SHA" ]; then
  echo "release: compose file drift (server=$COMPOSE_SHA repo=$WANT_COMPOSE_SHA)" >&2
  log "abort compose-drift server=$COMPOSE_SHA repo=$WANT_COMPOSE_SHA actor=$ACTOR"
  exit 3
fi

# 发布标识只有一个来源：CI 传入的 IMAGE + TAG；服务器不再各自维护镜像地址。
write_release() {
  printf 'IMAGE=%s\nTAG=%s\n' "$1" "$2" >release.env.tmp
  chmod 600 release.env.tmp
  mv release.env.tmp release.env
}

rollback() {
  local rc=$?
  local step="${CURRENT_STEP:-preflight}"
  trap - ERR
  set +e
  log "fail tag=$TAG image=$IMAGE step=$step prev=${PREV_TAG:-none} rc=$rc actor=$ACTOR env=${ENV_SHA:-unknown}"
  if [ -z "${PREV_TAG:-}" ]; then
    echo "release: no previous tag; manual intervention required" >&2
    "${COMPOSE[@]}" ps >&2 || true
    "${COMPOSE[@]}" logs --tail=80 api-gateway caddy >&2 || true
    exit 2
  fi
  [ -n "${PREV_IMAGE:-}" ] || PREV_IMAGE="$IMAGE"
  echo "release: rolling back to ${PREV_IMAGE}:${PREV_TAG}" >&2
  write_release "$PREV_IMAGE" "$PREV_TAG"
  "${COMPOSE_RUN[@]}" up -d --wait --wait-timeout 180 || true
  if curl -fsS --max-time 10 "https://${API_HOST}/healthz" >/dev/null; then
    log "rollback ok tag=$PREV_TAG image=$PREV_IMAGE"
    echo "release: rolled back to ${PREV_IMAGE}:${PREV_TAG}" >&2
  else
    log "rollback failed tag=$PREV_TAG image=$PREV_IMAGE"
    echo "release: rollback also unhealthy; inspect manually" >&2
  fi
  exit 1
}

CURRENT_STEP=preflight
trap rollback ERR

if [ -f .env ]; then
  echo "release: WARN 旧 .env 仍存在但不再被读取（P1 已切换 env/ 分层，确认后可归档）" >&2
fi
log "start tag=$TAG image=$IMAGE compose=$COMPOSE_SHA actor=$ACTOR env=$ENV_SHA"
write_release "$IMAGE" "$TAG"

CURRENT_STEP=pull
"${COMPOSE_RUN[@]}" pull

# 迁移在切版本之前：失败时旧代码仍在跑，损失最小。迁移只前滚，不回滚。
CURRENT_STEP=migrate
"${COMPOSE[@]}" run --rm migrate

CURRENT_STEP=switch
"${COMPOSE_RUN[@]}" up -d --wait --wait-timeout 180

# Alloy 的 config.alloy 是单文件 bind mount，sync-config 用 install + mv 原子替换会换
# inode；compose up 不会因为挂载文件内容变化而重建容器，且 Alloy 本身不监听配置变化，
# 所以必须强制重建 alloy，否则容器一直挂载旧配置（新增的抓取/外送不会生效）。
if [ -f env/alloy.env ]; then
  "${COMPOSE_RUN[@]}" up -d --wait --wait-timeout 180 --force-recreate alloy
fi

# 自检只打公网 /healthz：回环健康不代表 Caddy/TLS/安全组通。
CURRENT_STEP=verify
VERIFIED=0
for _ in $(seq 1 6); do
  if curl -fsS --max-time 10 "https://${API_HOST}/healthz" >/dev/null; then
    VERIFIED=1
    break
  fi
  sleep 10
done
if [ "$VERIFIED" != "1" ]; then
  echo "release: public healthz failed (https://${API_HOST}/healthz)" >&2
  false
fi

trap - ERR
log "ok tag=$TAG image=$IMAGE compose=$COMPOSE_SHA actor=$ACTOR env=$ENV_SHA"
docker image prune -f --filter until=168h >/dev/null 2>&1 || true
echo "release ok: tag=$TAG image=$IMAGE compose=$COMPOSE_SHA"
