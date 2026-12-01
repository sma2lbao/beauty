#!/usr/bin/env bash
# 校验 deploy/tencent/env.manifest 的 prefix 行与各服务 core/config.py 的 env_prefix 一致。
# 目的：新增服务或改前缀后，变量归属清单不会静默过期。
set -euo pipefail
cd "$(dirname "$0")/.."

manifest=deploy/tencent/env.manifest
tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
awk '$1 == "prefix" { print $3 " " $2 }' "$manifest" | sort >"$tmp"

status=0
fail() { echo "check-env-manifest: FAIL $*" >&2; status=1; }

# 代码 → 清单
for cfg in services/*/*/core/config.py; do
  svc="$(printf '%s' "$cfg" | cut -d/ -f2)"
  prefix="$(sed -n 's/.*env_prefix="\([A-Z0-9_]*\)__".*/\1/p' "$cfg" | head -1)"
  if [ -z "$prefix" ]; then fail "$cfg 未找到 env_prefix"; continue; fi
  want="$(awk -v s="$svc" '$1 == s { print $2 }' "$tmp")"
  if [ -z "$want" ]; then
    fail "服务 ${svc}（前缀 ${prefix}__）未登记在 $manifest"
  elif [ "$want" != "$prefix" ]; then
    fail "$svc 前缀不一致：manifest=$want code=$prefix"
  fi
done

# 清单 → 代码
while read -r svc prefix; do
  [ -n "$svc" ] || continue
  found=0
  for cfg in services/"$svc"/*/core/config.py; do
    [ -f "$cfg" ] || continue
    found=1
    sed -n "s/.*env_prefix=\"${prefix}__\".*/hit/p" "$cfg" | grep -q hit \
      || fail "$svc 的 $cfg 里没有 env_prefix=${prefix}__"
  done
  [ "$found" = 1 ] || fail "$manifest 登记了不存在的服务 $svc"
done <"$tmp"

exit "$status"
