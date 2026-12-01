#!/usr/bin/env bash
# check-python-size.sh —— W5 R-45 Python 体量 ratchet（RFC-006 §4 R-45）
#
# 判据: services/ 与 packages/ 下所有 .py（排除 migrations/ 与构建产物目录）单文件 ≤500 行;
#       源文件与测试文件同一口径（W4 R-39a/R-39b 的出口指标）。
# 例外: 内联白名单（路径 + 基线行数 + 原因）。命中白名单只打 WARN,不计失败;
#       登记了基线行数的文件一旦继续变长,重新计为违规——基线是"冻结当前债务、只许缩不许涨",
#       不是免检。拆小到 ≤500 行后删除对应条目。未登记的违规 EXIT 1。
# 用法: bash scripts/check-python-size.sh
#
# 说明: 用 git ls-files --cached --others --exclude-standard 取文件,
#       这样未提交的新增文件也会被检查（防止拆分过程中漏扫）;
#       行数用 awk 'END{print NR}' 统计,避免无尾换行文件被 wc -l 少算一行。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

LIMIT=500

# ── 例外登记（RFC-006 §5 D1）────────────────────────────────────
# 每条: <仓库相对路径>|<基线行数或 ->|<原因>
#   基线段 = 允许的最大行数（超出即违规）；- = 不做行数约束（结构性例外）。
#   2026-11-30 债务基线：W5 ratchet 落地后，W6 波次自然长大的 15 个文件在此冻结为当日行数，
#   主分支因此不再一路红灯；它们只许缩不许涨，拆分到 ≤500 行后删掉条目。
#   新增条目必须同时写清波次与拆分方向，避免白名单变成垃圾场。
#   基线段按 50 行向上取整（就近取整给仍在改的文件留一个抽屉），超出一个整桶即违规。
ALLOWLIST=(
  "services/tool-service/helpers/fs_helper.py|-|D1: python3 -c 注入沙箱的单文件 stdlib 脚本,拆分需改执行契约"
  "services/workspace-service/workspace/services/sandbox_provider/sandboxd.py|950|B: 2026-11 沙箱 provider 波次;待按 sandboxd 协议/客户端/编排三段拆"
  "services/eval-service/eval_service/services/evals.py|900|B: 2026-11 eval-service 波次;待按运行、用例、基线三段拆"
  "services/api-gateway/api_gateway/services/blog_mcp.py|700|B: 2026-12 操作指引;工具声明已拆到 blog_mcp_catalog.py,执行器待按读写拆分"
  "services/connector-service/connector/providers/github_tools.py|750|B: 2026-11 GitHub 工具波次;待按读工具/写工具拆分"
  "services/tool-service/tool_service/api/v1/tools.py|700|B: 内置工具路由;待按 catalog 与 execute 拆"
  "services/agent-orchestrator/tests/test_context_refs.py|650|B: 测试文件;待按上下文引用场景拆成多个文件"
  "services/agent-orchestrator/agent_orchestrator/services/run_recovery.py|600|B: 待按恢复阶段拆分"
  "services/api-gateway/tests/test_mcp_blog.py|600|B: 测试文件;MCP writer 白名单在改,基线按工作区现值冻结;待按工具/鉴权场景拆"
  "services/connector-service/tests/test_github_tools.py|600|B: 测试文件;待按读写工具拆"
  "services/workspace-service/tests/test_sandbox_provider_sandboxd.py|600|B: 测试文件;待按生命周期/隔离拆"
  "services/agent-orchestrator/tests/test_evals.py|550|B: 测试文件;待按 runner/评分拆"
  "services/agent-orchestrator/agent_orchestrator/evals/runner.py|550|B: 待按阶段执行与评分拆"
  "services/workspace-service/workspace/services/sandbox_provider/microsandbox.py|550|B: 待与 sandboxd.py 共用协议层"
  "services/agent-orchestrator/tests/test_tool_client_http.py|550|B: 测试文件;待按协议/错误分支拆"
  "packages/common/common/tools.py|550|B: 公共工具库;待按工具类别拆分"
)

is_allowed() {
  local target="$1"
  local entry rest
  for entry in "${ALLOWLIST[@]}"; do
    if [ "${entry%%|*}" = "$target" ]; then
      rest="${entry#*|}"
      ALLOW_BASELINE="${rest%%|*}"
      ALLOW_REASON="${rest#*|}"
      return 0
    fi
  done
  return 1
}

echo "== Python 体量检查: 单文件 ≤${LIMIT} 行（排除 migrations/）=="

VIOLATIONS=()
WARNINGS=()
SCANNED=0

while IFS= read -r f; do
  [ -z "$f" ] && continue
  case "$f" in
    *.py) ;;
    *) continue ;;
  esac
  # 排除迁移与生成物（git 已忽略的通常不会出现,这里兜底显式目录）
  case "$f" in
    */migrations/* | */.venv/* | */node_modules/* | */dist/* | */out-tsc/* | */.nx/* | */coverage/* | */reports/*) continue ;;
  esac
  # 索引里存在、工作区已删除（拆分中删旧文件但尚未提交）时跳过,
  # 否则 awk 读不到文件会在 set -e 下中断整个检查
  [ -f "$f" ] || continue
  lines=$(awk 'END { print NR }' "$f")
  SCANNED=$((SCANNED + 1))
  if [ "$lines" -gt "$LIMIT" ]; then
    if is_allowed "$f"; then
      # 基线是硬上限：允许维持债务，不允许债务变大。
      if [ "$ALLOW_BASELINE" != "-" ] && [ "$lines" -gt "$ALLOW_BASELINE" ]; then
        VIOLATIONS+=("$lines $f (基线 $ALLOW_BASELINE,不得继续变长)")
      else
        WARNINGS+=("$lines $f (基线 $ALLOW_BASELINE: $ALLOW_REASON)")
      fi
    else
      VIOLATIONS+=("$lines $f")
    fi
  fi
done < <(git ls-files --cached --others --exclude-standard -- 'services/**/*.py' 'packages/**/*.py' | sort -u)

echo "  扫描 $SCANNED 个 .py 文件（阈值 ${LIMIT}）"

if [ "${#WARNINGS[@]}" -gt 0 ]; then
  echo "  [WARN] 白名单/债务基线内超限文件（不阻断）:"
  printf '%s\n' "${WARNINGS[@]}" | sort -rn | sed 's/^/    /'
fi

if [ "${#VIOLATIONS[@]}" -gt 0 ]; then
  echo "  [违规] 超过 ${LIMIT} 行:"
  printf '%s\n' "${VIOLATIONS[@]}" | sort -rn | sed 's/^/    /'
  echo "  [FAIL] ${#VIOLATIONS[@]} 个文件超限（拆分或按 RFC 登记例外）"
  exit 1
fi

echo "  [PASS] 无未登记的超限文件"
exit 0