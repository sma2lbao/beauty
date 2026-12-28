#!/usr/bin/env bash
# 把平铺的 deploy/tencent/.env 拆成分层配置（P1）：
#   env/platform.env            compose 自用项（API_HOST；不进业务进程配置）
#   env/services/<service>.env  仅该服务注入（<PREFIX>__*、第三方密钥，以及
#                               按前缀展开的共享字段，见下）
#   env/hosts/node.env          本节点覆盖层（默认空；最后注入，优先级最高）
#   env/alloy.env               观测外送凭据（日志 + 指标；仅 Alloy 注入；可选，manifest 的 alloy 归属）
#
# 共享字段（manifest 的 common）按服务前缀展开：服务的 pydantic-settings 设了
# env_prefix="<PREFIX>__"，只认 <PREFIX>__<KEY>，无前缀写法会被静默忽略
# （曾导致生产 ENV 一直取默认 dev、日志走 Console 而非 JSON）。
#
# 别名（如 SANDBOXD_URL）按 env.manifest 的 alias 目标改写为前缀键。
# 只在迁移时跑一次；生成后 compose 只读 env/，不再读 .env。
#
# 用法：split-deploy-env.sh [--source FILE] [--out DIR] [--env-name NAME]
#                           [--manifest FILE] [--audit FILE] [--force] [--keep-failed]
set -Eeuo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
OUT=""
SOURCE=""
ENV_NAME="prod"
MANIFEST=""
AUDIT=""
FORCE=0
KEEP_FAILED=0

usage() {
  printf "%s\n" \
    "用法: split-deploy-env.sh [--source FILE] [--out DIR] [--env-name NAME]" \
    "                         [--manifest FILE] [--audit FILE] [--force] [--keep-failed]" \
    "" \
    "默认: --out $(cd "$SCRIPT_DIR/.." && pwd)  --source <out>/.env" \
    "      --manifest <out>/env.manifest  --audit <script dir>/env-audit.sh"
}
fail() { echo "split-deploy-env: $*" >&2; exit 1; }
warn() { echo "split-deploy-env: WARN $*" >&2; }

while [ "$#" -gt 0 ]; do
  case "$1" in
    --source) SOURCE="${2:?}"; shift 2 ;;
    --out) OUT="${2:?}"; shift 2 ;;
    --env-name) ENV_NAME="${2:?}"; shift 2 ;;
    --manifest) MANIFEST="${2:?}"; shift 2 ;;
    --audit) AUDIT="${2:?}"; shift 2 ;;
    --force) FORCE=1; shift ;;
    --keep-failed) KEEP_FAILED=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage; exit 2 ;;
  esac
done

[ -n "$OUT" ] || OUT="$SCRIPT_DIR/.."
[ -d "$OUT" ] || fail "out dir not found: $OUT"
OUT="$(cd "$OUT" && pwd)"
[ -n "$SOURCE" ] || SOURCE="$OUT/.env"
[ -n "$MANIFEST" ] || MANIFEST="$OUT/env.manifest"
[ -n "$AUDIT" ] || AUDIT="$SCRIPT_DIR/env-audit.sh"

[ -f "$SOURCE" ] || fail "source env not found: $SOURCE"
[ -f "$MANIFEST" ] || fail "manifest not found: $MANIFEST"
[ -x "$AUDIT" ] || fail "env-audit not found/executable: $AUDIT"

ENV_DIR="$OUT/env"
case "$ENV_DIR" in
  */env) : ;;
  *) fail "refusing to manage non-env directory: $ENV_DIR" ;;
esac
[ "$ENV_DIR" = "/env" ] && fail "refusing to use /env"
if [ -d "$ENV_DIR" ] && [ "$FORCE" != 1 ]; then
  fail "$ENV_DIR 已存在；确认要重建请加 --force（旧目录会改名为 env.bak.<ts>）"
fi

WORK="$(mktemp -d)"
trap "rm -rf \"$WORK\"" EXIT

PREFIXES="$WORK/prefixes"; ALIASES="$WORK/aliases"; DEPLOY="$WORK/deploy"; COMMON="$WORK/common"; ALLOY="$WORK/alloy"; REQUIRES="$WORK/requires"
: >"$PREFIXES"; : >"$ALIASES"; : >"$DEPLOY"; : >"$COMMON"; : >"$ALLOY"; : >"$REQUIRES"
while IFS=" " read -r kind a b c; do
  case "$kind" in
    ""|"#"*) continue ;;
    prefix) printf "%s %s\n" "$a" "$b" >>"$PREFIXES" ;;
    alias) printf "%s %s\n" "$a" "$c" >>"$ALIASES" ;;
    deploy) printf "%s\n" "$a" >>"$DEPLOY" ;;
    common) printf "%s\n" "$a" >>"$COMMON" ;;
    alloy) printf "%s\n" "$a" >>"$ALLOY" ;;
    require) printf "%s %s\n" "$a" "$b" >>"$REQUIRES" ;;
  esac
done <"$MANIFEST"

prefix_service() { grep "^$1 " "$PREFIXES" | head -1 | cut -d" " -f2; }
alias_target() { grep "^$1 " "$ALIASES" | head -1 | cut -d" " -f2; }

OUT_TREE="$WORK/out/env"
mkdir -p "$OUT_TREE/services" "$OUT_TREE/hosts"
SRC_SHA="$(sha256sum "$SOURCE" | cut -c1-12)"
STAMP="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

write_header() { # $1=file $2=desc
  {
    printf "# %s\n" "$2"
    printf "# 由 deploy/tencent/scripts/split-deploy-env.sh 生成: source=%s sha=%s at=%s\n" "$SOURCE" "$SRC_SHA" "$STAMP"
    printf "# 运行时由 compose 按服务注入; 修改配置请直接改本文件.\n#\n"
  } >"$1"
}

comments=()
flush_comments() { # $1=file
  [ "${#comments[@]}" -gt 0 ] || return 0
  local c
  for c in "${comments[@]}"; do printf "%s\n" "$c" >>"$1"; done
  comments=()
}

append_key() { # $1=file $2=desc $3=key $4=value
  [ -f "$1" ] || write_header "$1" "$2"
  if grep -qxF -- "$3=$4" "$1"; then
    warn "重复键值已存在, 跳过: $3"
    comments=()
    return 0
  fi
  if grep -q -- "^$3=" "$1"; then
    fail "冲突: $1 里 $3 已有不同值(别名与显式键同时存在)"
  fi
  flush_comments "$1"
  printf "%s=%s\n" "$3" "$4" >>"$1"
}

resolve_target() { # $1=key -> "service|<svc>|<outkey>" / "shared|<key>" / "platform|<key>" / "alloy|<key>" / "skip|<key>" / "unknown|<key>"
  local key="$1" p svc target
  case "$key" in
    *__*)
      p="${key%%__*}"
      svc="$(prefix_service "$p")"
      if [ -n "$svc" ]; then printf "service|%s|%s\n" "$svc" "$key"; return 0; fi
      ;;
  esac
  target="$(alias_target "$key")"
  if [ -n "$target" ]; then
    p="${target%%__*}"
    svc="$(prefix_service "$p")"
    if [ -n "$svc" ]; then printf "service|%s|%s\n" "$svc" "$target"; return 0; fi
    printf "unknown|%s\n" "$key"; return 0
  fi
  if grep -qx "$key" "$COMMON"; then printf "shared|%s\n" "$key"; return 0; fi
  if grep -qx "$key" "$ALLOY"; then printf "alloy|%s\n" "$key"; return 0; fi
  if grep -qx "$key" "$DEPLOY"; then
    case "$key" in
      API_HOST) printf "platform|%s\n" "$key" ;;
      *) printf "skip|%s\n" "$key" ;;
    esac
    return 0
  fi
  printf "unknown|%s\n" "$key"
}

SAW_ENV=0
while IFS= read -r line || [ -n "$line" ]; do
  case "$line" in
    "" ) continue ;;
    "#"* ) comments[${#comments[@]}]="$line"; continue ;;
  esac
  case "$line" in
    "export "*) line="${line#export }" ;;
  esac
  case "$line" in
    *=*) : ;;
    *) warn "跳过非 KEY=VALUE 行: $line"; continue ;;
  esac
  key="${line%%=*}"
  key="$(printf "%s" "$key" | tr -d "[:space:]")"
  value="${line#*=}"
  [ -n "$key" ] || { warn "空键, 跳过"; continue; }
  case "$key" in
    *[!A-Za-z0-9_]*) fail "非法键名: $key" ;;
  esac
  resolved="$(resolve_target "$key")"
  IFS="|" read -r kind a b <<<"$resolved"
  case "$kind" in
    service)
      [ -n "$b" ] || fail "别名 $key 缺少收敛目标(检查 env.manifest 的 alias 行)"
      append_key "$OUT_TREE/services/$a.env" "服务层: $a (仅该服务注入)" "$b" "$value"
      ;;
    platform)
      append_key "$OUT_TREE/platform.env" "平台层: compose 自用(API_HOST; 不进业务进程配置)" "$a" "$value"
      ;;
    shared)
      # 共享字段按服务前缀展开：服务只读 <PREFIX>__<KEY>（见文件头）。
      while read -r p svc; do
        [ -n "$p" ] || continue
        append_key "$OUT_TREE/services/$svc.env" "服务层: $svc (仅该服务注入)" "${p}__$a" "$value"
      done <"$PREFIXES"
      comments=()
      [ "$a" = "ENV" ] && SAW_ENV=1
      ;;
    alloy)
      append_key "$OUT_TREE/alloy.env" "观测外送层: 仅 Alloy 注入(Grafana Cloud 日志/指标凭据)" "$a" "$value"
      ;;
    skip)
      warn "跳过 deploy 键 $key (由 release.env 承载, 不进入容器配置)"
      ;;
    *)
      fail "无法归属的键: $key (更新 env.manifest 的 prefix/alias/common/deploy/alloy)"
      ;;
  esac
done <"$SOURCE"

PLATFORM="$OUT_TREE/platform.env"
[ -f "$PLATFORM" ] || write_header "$PLATFORM" "平台层: compose 自用(API_HOST; 不进业务进程配置)"
grep -q "^API_HOST=" "$PLATFORM" || fail "source 缺少 API_HOST(compose 入口域名)"
if [ "$SAW_ENV" = 0 ]; then
  # 源文件没有 ENV：按 --env-name（默认 prod）补到每个服务层。写无前缀 ENV 没用——
  # 服务的 env_prefix 只认 <PREFIX>__ENV。
  while read -r p svc; do
    [ -n "$p" ] || continue
    append_key "$OUT_TREE/services/$svc.env" "服务层: $svc (仅该服务注入)" "${p}__ENV" "$ENV_NAME"
  done <"$PREFIXES"
fi

HOST="$OUT_TREE/hosts/node.env"
write_header "$HOST" "主机层: 本节点覆盖(最后注入, 优先级最高; 默认为空)"

# 迁移作业专用: 只含 DB 连接与版本表, 避免把业务密钥注入 migrate 容器.
MIGRATE_ENV="$OUT_TREE/migrate.env"
write_header "$MIGRATE_ENV" "迁移作业专用: 仅数据库连接与 alembic 版本表"
while read -r req_svc req_field; do
  [ -n "$req_svc" ] || continue
  req_prefix="$(grep " $req_svc\$" "$PREFIXES" | head -1 | cut -d" " -f1)"
  [ -n "$req_prefix" ] || continue
  req_file="$OUT_TREE/services/$req_svc.env"
  [ -f "$req_file" ] || continue
  for req_key in "${req_prefix}__DATABASE_URL" "${req_prefix}__ALEMBIC_VERSION_TABLE"; do
    req_line="$(grep -m1 "^$req_key=" "$req_file" || true)"
    [ -n "$req_line" ] || continue
    printf "%s\n" "$req_line" >>"$MIGRATE_ENV"
  done
done <"$REQUIRES"

# 生成后先审计: 任何归属/必填问题都不落盘.
audit_files=("$PLATFORM" "$HOST" "$MIGRATE_ENV")
for f in "$OUT_TREE"/services/*.env; do [ -f "$f" ] && audit_files+=("$f"); done
if [ -f "$OUT_TREE/alloy.env" ]; then audit_files+=("$OUT_TREE/alloy.env"); fi
if ! "$AUDIT" "$MANIFEST" "${audit_files[@]}"; then
  if [ "$KEEP_FAILED" = 1 ]; then warn "生成结果保留在 $OUT_TREE"; fi
  fail "分层配置审计未通过, 未写入 $ENV_DIR"
fi

BACKUP=""
if [ -d "$ENV_DIR" ]; then
  BACKUP="$OUT/env.bak.$(date +%Y%m%d%H%M%S)"
  mv "$ENV_DIR" "$BACKUP"
fi
install -d -m 700 "$ENV_DIR"
cp -R "$OUT_TREE/." "$ENV_DIR/"
find "$ENV_DIR" -type d -exec chmod 700 {} +
find "$ENV_DIR" -type f -exec chmod 600 {} +

echo "split-deploy-env: 完成 -> $ENV_DIR"
[ -z "$BACKUP" ] || echo "  旧目录已备份: $BACKUP"
echo "  源文件 $SOURCE 未删除(compose 不再读取; 确认后可归档)"
echo "  下一步: 确认 release.env 的 IMAGE/TAG, 再跑 docker compose config -q"
for f in "$ENV_DIR/platform.env" "$ENV_DIR/migrate.env" "$ENV_DIR/hosts/node.env" "$ENV_DIR/alloy.env" "$ENV_DIR"/services/*.env; do
  [ -f "$f" ] || continue
  printf "  %-44s %s keys\n" "${f#"$ENV_DIR"/}" "$(grep -c "^[A-Za-z_][A-Za-z0-9_]*=" "$f" || true)"
done
