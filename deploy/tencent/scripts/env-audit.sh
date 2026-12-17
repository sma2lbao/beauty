#!/usr/bin/env bash
# 校验部署 env 文件：键归属、必填项、重复键。
#
# 用法：env-audit.sh <manifest> <env-file> [env-file...]
# 退出码：0=通过；1=有 FAIL；2=用法/文件错误。WARN 不阻断（只提示未归属的键）。
# 仅依赖 bash 3.2 + coreutils/gawk，服务器上可直接跑（release.sh 在发布前调用）。
set -euo pipefail

usage() { echo "usage: env-audit.sh <manifest> <env-file> [env-file...]" >&2; exit 2; }
[ "$#" -ge 2 ] || usage
MANIFEST="$1"; shift
[ -f "$MANIFEST" ] || { echo "env-audit: manifest not found: $MANIFEST" >&2; exit 2; }

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
: >"$tmp/prefixes"; : >"$tmp/aliases"; : >"$tmp/deploy"; : >"$tmp/common"; : >"$tmp/alloy"; : >"$tmp/requires"

while read -r kind a b c; do
  case "$kind" in
    prefix)  printf '%s %s\n' "$a" "$b" >>"$tmp/prefixes" ;;
    alias)   printf '%s %s\n' "$a" "$c" >>"$tmp/aliases" ;;
    deploy)  printf '%s\n' "$a" >>"$tmp/deploy" ;;
    common)  printf '%s\n' "$a" >>"$tmp/common" ;;
    alloy)   printf '%s\n' "$a" >>"$tmp/alloy" ;;
    require) printf '%s %s\n' "$a" "$b" >>"$tmp/requires" ;;
  esac
done < <(sed -e 's/#.*//' -e 's/[[:space:]]*$//' -e '/^[[:space:]]*$/d' "$MANIFEST")

status=0
fail() { echo "env-audit: FAIL $*" >&2; status=1; }
warn() { echo "env-audit: WARN $*" >&2; }

: >"$tmp/keys.all"
i=0
for f in "$@"; do
  i=$((i + 1))
  if [ ! -f "$f" ]; then fail "env file not found: $f"; continue; fi
  keyfile="$tmp/keys.$i"
  awk -F= '/^[[:space:]]*#/ {next} /^[[:space:]]*$/ {next} {k=$1; gsub(/[[:space:]]/, "", k); if (k != "") print k}' "$f" >"$keyfile"
  dups="$(sort "$keyfile" | uniq -d | tr '\n' ' ')"
  [ -z "$dups" ] || fail "$f 存在重复键: $dups"
  cat "$keyfile" >>"$tmp/keys.all"
done

if [ ! -s "$tmp/keys.all" ]; then
  fail "没有解析到任何键（检查 env 文件格式）"
fi

# 归属：前缀变量必须在清单里；deploy/alias/common/alloy 直接放行；其余只告警。
# 注意：无前缀 common 键只在存量平铺 .env 里合法；分层模板（.env.example/）、env/、env.enc/ 的服务层文件见下一段。
while read -r key; do
  [ -n "$key" ] || continue
  case "$key" in
    *__*)
      p="${key%%__*}"
      if ! cut -d' ' -f1 "$tmp/prefixes" | grep -qx "$p"; then
        fail "$key 的前缀 ${p}__ 未登记在 manifest（新增服务/改前缀时同步）"
      fi
      ;;
    *)
      if grep -qx "$key" "$tmp/deploy" || grep -qx "$key" "$tmp/common" || grep -qx "$key" "$tmp/alloy" || cut -d' ' -f1 "$tmp/aliases" | grep -qx "$key"; then
        :
      else
        warn "$key 无归属：既不是服务前缀变量，也不在 deploy/common/alloy/alias 清单（拼写错会被静默忽略）"
      fi
      ;;
  esac
done <"$tmp/keys.all"

# 服务层禁止出现无前缀的共享键：服务的 pydantic-settings 设了 env_prefix="<PREFIX>__"，
# 无前缀写法会被静默忽略（生产曾因此一直取默认 ENV=dev，日志退化成 Console 文本）。
for f in "$@"; do
  case "$f" in
    */services/*.env) ;;
    *) continue ;;
  esac
  while read -r key; do
    [ -n "$key" ] || continue
    case "$key" in
      *__*) continue ;;
    esac
    if grep -qx "$key" "$tmp/common"; then
      fail "$f: 共享键 $key 必须写成 <PREFIX>__${key}（无前缀写法服务读不到）"
    fi
  done < <(awk -F= '/^[[:space:]]*#/ {next} /^[[:space:]]*$/ {next} {k=$1; gsub(/[[:space:]]/, "", k); if (k != "") print k}' "$f")
done

# 必填：require <service> <FIELD> → <PREFIX>__<FIELD>
while read -r svc field; do
  [ -n "$svc" ] || continue
  prefix="$(awk -v s="$svc" '$2 == s { print $1; exit }' "$tmp/prefixes")"
  if [ -z "$prefix" ]; then fail "require 指向未知服务: $svc"; continue; fi
  key="${prefix}__${field}"
  grep -qx "$key" "$tmp/keys.all" || fail "缺少必填 ${key}（${svc}）"
done <"$tmp/requires"

[ "$status" -eq 0 ] || exit 1
echo "env-audit: OK ($# file(s), $(wc -l <"$tmp/keys.all" | tr -d ' ') keys)"
