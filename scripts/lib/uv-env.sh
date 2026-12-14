#!/usr/bin/env bash
# uv 缓存定位(shim):由 scripts/ 下的包装脚本 source。
#
# 受限环境(如 agent 沙箱)下 ~/.cache/uv 不可写,统一回落到仓库本地缓存;
# 外部已显式设置 UV_CACHE_DIR / UV_PYTHON_INSTALL_DIR 时尊重不覆盖。
#
# 用法(在脚本定义 ROOT 之后):
#   source "$ROOT/scripts/lib/uv-env.sh" "$ROOT"
#
# 之前该逻辑在 dev/eval/platform/golden-run/refactor-gate 与 project.json 里
# 复制了多份,默认路径不一致时本地与 CI 行为会漂移。
# 跨平台(Node)对应物是 scripts/run-with-uv-env.mjs:Nx project.json 与根 npm
# 脚本都走它,本文件只给仍保留的 POSIX 脚本(golden-run/eval/refactor-gate)用。

_uv_root="${1:-${ROOT:-$PWD}}"
if [ -z "${UV_CACHE_DIR:-}" ]; then
  export UV_CACHE_DIR="$_uv_root/.uv-cache"
fi
if [ -z "${UV_PYTHON_INSTALL_DIR:-}" ]; then
  export UV_PYTHON_INSTALL_DIR="$_uv_root/.uv-python"
fi
unset _uv_root
