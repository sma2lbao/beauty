#!/usr/bin/env bash
# 从 SOPS 密文（或目录 fixture）渲染 deploy/tencent/env/，供 compose 注入。
# 设计见 docs/operations/cd-env-management.md §4.2。
#
# 用法：
#   env-bootstrap.sh --provider sops [--node <host>] [--out DIR]
#   env-bootstrap.sh --provider dir  --in DIR --out DIR
#   env-bootstrap.sh --import [--force]          # 把 <out>/env 加密成 <out>/env.enc
#   env-bootstrap.sh --check                     # 只比对，不替换
#
# 安全约定：解密结果只写文件，不打印值；失败保留上一份 env/；临时目录 0700。
set -Eeuo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
OUT=""
PROVIDER="sops"
IN_DIR=""
ENC_DIR=""
NODE=""
MANIFEST=""
AUDIT=""
MODE="render"
FORCE=0

usage() {
  printf "%s\n" \
    "用法: env-bootstrap.sh [--provider sops|dir] [--node HOST] [--out DIR]" \
    "                       [--in DIR] [--enc DIR] [--manifest FILE] [--audit FILE]" \
    "                       [--import] [--check] [--force]" \
    "" \
    "默认: --out <script dir>/..  --enc <out>/env.enc  --in <out>/env" \
    "      --manifest <out>/env.manifest  --audit <script dir>/env-audit.sh"
}
fail() { echo "env-bootstrap: $*" >&2; exit 1; }
warn() { echo "env-bootstrap: WARN $*" >&2; }

while [ "$#" -gt 0 ]; do
  case "$1" in
    --provider) PROVIDER="${2:?}"; shift 2 ;;
    --in) IN_DIR="${2:?}"; shift 2 ;;
    --out) OUT="${2:?}"; shift 2 ;;
    --enc) ENC_DIR="${2:?}"; shift 2 ;;
    --node) NODE="${2:?}"; shift 2 ;;
    --manifest) MANIFEST="${2:?}"; shift 2 ;;
    --audit) AUDIT="${2:?}"; shift 2 ;;
    --import) MODE="import"; shift ;;
    --check) MODE="check"; shift ;;
    --force) FORCE=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) fail "unknown argument: $1" ;;
  esac
done

[ -n "$OUT" ] || OUT="$SCRIPT_DIR/.."
[ -d "$OUT" ] || fail "out dir not found: $OUT"
OUT="$(cd "$OUT" && pwd)"
[ -n "$NODE" ] || NODE="${BEAUTY_NODE:-$(hostname -s 2>/dev/null || hostname 2>/dev/null || echo node)}"
[ -n "$ENC_DIR" ] || ENC_DIR="$OUT/env.enc"
[ -n "$MANIFEST" ] || MANIFEST="$OUT/env.manifest"
[ -n "$AUDIT" ] || AUDIT="$SCRIPT_DIR/env-audit.sh"
[ -n "$IN_DIR" ] || IN_DIR="$OUT/env"
[ -f "$MANIFEST" ] || fail "manifest not found: $MANIFEST"
[ -x "$AUDIT" ] || fail "env-audit not executable: $AUDIT"
case "$PROVIDER" in sops|dir) : ;; *) fail "provider must be sops|dir: $PROVIDER" ;; esac

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

encrypt_import() {
  [ "$PROVIDER" = "sops" ] || fail "--import 只支持 --provider sops"
  command -v sops >/dev/null 2>&1 || fail "sops not found"
  [ -f "$OUT/.sops.yaml" ] || fail "missing $OUT/.sops.yaml（从 .sops.yaml.example 复制并填 age 公钥）"
  [ -d "$OUT/env" ] || fail "no plaintext $OUT/env to import"
  if [ -d "$ENC_DIR" ] && [ "$FORCE" != "1" ]; then
    fail "$ENC_DIR 已存在；确认覆盖请加 --force（不会删除多余旧文件）"
  fi
  mkdir -p "$ENC_DIR"
  count=0
  while IFS= read -r src; do
    rel="${src#"$OUT/env/"}"
    dst="$ENC_DIR/$rel"
    mkdir -p "$(dirname "$dst")"
    tmp_out="$dst.tmp"
    ( cd "$OUT" && sops --encrypt \
        --config "$OUT/.sops.yaml" \
        --input-type dotenv --output-type dotenv \
        "env/$rel" > "$tmp_out" ) || { rm -f "$tmp_out"; fail "sops encrypt failed: $rel"; }
    mv "$tmp_out" "$dst"
    count=$((count + 1))
  done < <(find "$OUT/env" -type f -name "*.env" | sort)
  [ "$count" -gt 0 ] || fail "no *.env under $OUT/env"
  echo "env-bootstrap: imported $count file(s) -> $ENC_DIR"
  echo "  下一步：git add $ENC_DIR $OUT/.sops.yaml，提交后用 --provider sops 渲染"
}

render_sops() {
  command -v sops >/dev/null 2>&1 || fail "sops not found"
  [ -d "$ENC_DIR" ] || fail "env.enc not found: $ENC_DIR（先 --import）"
  if [ -z "${SOPS_AGE_KEY_FILE:-}" ] && [ -f /etc/beauty/age.key ]; then
    export SOPS_AGE_KEY_FILE=/etc/beauty/age.key
  fi
  [ -n "${SOPS_AGE_KEY_FILE:-}" ] || fail "age key not set: SOPS_AGE_KEY_FILE or /etc/beauty/age.key"
  [ -f "${SOPS_AGE_KEY_FILE}" ] || fail "age key not found: ${SOPS_AGE_KEY_FILE}"
  dest="$TMP/out/env"
  mkdir -p "$dest/services" "$dest/hosts"
  while IFS= read -r src; do
    rel="${src#"$ENC_DIR/"}"
    case "$rel" in hosts/*) continue ;; esac
    mkdir -p "$(dirname "$dest/$rel")"
    sops --decrypt --input-type dotenv --output-type dotenv "$src" > "$dest/$rel" \
      || fail "sops decrypt failed: $rel"
  done < <(find "$ENC_DIR" -type f -name "*.env" | sort)
  host_src=""
  if [ -f "$ENC_DIR/hosts/$NODE.env" ]; then
    host_src="$ENC_DIR/hosts/$NODE.env"
  elif [ -f "$ENC_DIR/hosts/node.env" ]; then
    host_src="$ENC_DIR/hosts/node.env"
  fi
  if [ -n "$host_src" ]; then
    sops --decrypt --input-type dotenv --output-type dotenv "$host_src" > "$dest/hosts/node.env" \
      || fail "sops decrypt failed: $host_src"
  else
    printf "# 主机层: 没有 %s 的节点级配置\n" "$NODE" > "$dest/hosts/node.env"
  fi
  RENDER_ROOT="$dest"
}

render_dir() {
  [ -d "$IN_DIR" ] || fail "dir source not found: $IN_DIR"
  [ -f "$IN_DIR/platform.env" ] || fail "missing platform.env in $IN_DIR"
  dest="$TMP/out/env"
  mkdir -p "$dest"
  cp -R "$IN_DIR/." "$dest/"
  if [ -f "$IN_DIR/hosts/$NODE.env" ]; then
    cp "$IN_DIR/hosts/$NODE.env" "$dest/hosts/node.env"
  elif [ ! -f "$IN_DIR/hosts/node.env" ]; then
    mkdir -p "$dest/hosts"
    printf "# 主机层: 没有 %s 的节点级配置\n" "$NODE" > "$dest/hosts/node.env"
  fi
  RENDER_ROOT="$dest"
}

audit_render() {
  files=("$RENDER_ROOT/platform.env" "$RENDER_ROOT/migrate.env" "$RENDER_ROOT/hosts/node.env")
  for f in "$RENDER_ROOT"/services/*.env; do
    [ -f "$f" ] && files+=("$f")
  done
  # 日志外送凭据可选层：存在才审计（manifest 的 alloy 归属）
  if [ -f "$RENDER_ROOT/alloy.env" ]; then files+=("$RENDER_ROOT/alloy.env"); fi
  for f in "${files[@]}"; do
    [ -f "$f" ] || fail "rendered file missing: $f"
  done
  "$AUDIT" "$MANIFEST" "${files[@]}" || fail "env audit failed; 未替换 $OUT/env"
}

check_drift() {
  [ -d "$OUT/env" ] || fail "no current $OUT/env to compare"
  drift="$(diff -rq "$OUT/env" "$RENDER_ROOT" 2>&1 || true)"
  if [ -z "$drift" ]; then
    echo "env-bootstrap: no drift (node=$NODE)"
    exit 0
  fi
  echo "env-bootstrap: drift detected (node=$NODE)" >&2
  printf "%s\n" "$drift" >&2
  exit 1
}

install_render() {
  backup=""
  if [ -d "$OUT/env" ]; then
    backup="$OUT/env.bak.$(date +%Y%m%d%H%M%S)"
    mv "$OUT/env" "$backup"
  fi
  install -d -m 700 "$OUT/env"
  cp -R "$RENDER_ROOT/." "$OUT/env/"
  find "$OUT/env" -type d -exec chmod 700 {} +
  find "$OUT/env" -type f -exec chmod 600 {} +
  echo "env-bootstrap: rendered -> $OUT/env (node=$NODE, provider=$PROVIDER)"
  [ -z "$backup" ] || echo "  previous env/ -> $backup"
  for f in "$OUT/env/platform.env" "$OUT/env/migrate.env" "$OUT/env/hosts/node.env" "$OUT/env/alloy.env" "$OUT"/env/services/*.env; do
    [ -f "$f" ] || continue
    printf "  %-40s %s keys\n" "${f#"$OUT/env/"}" "$(grep -c "^[A-Za-z_][A-Za-z0-9_]*=" "$f" || true)"
  done
}

if [ "$MODE" = "import" ]; then
  encrypt_import
  exit 0
fi

case "$PROVIDER" in
  sops) render_sops ;;
  dir) render_dir ;;
esac
audit_render
if [ "$MODE" = "check" ]; then
  check_drift
fi
install_render
