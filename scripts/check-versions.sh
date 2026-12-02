#!/usr/bin/env bash
# check-versions.sh —— W4 R-34 版本一致性门禁。
#
# 断言:
#   1) 22 处版本字段全部 = 根 package.json 的 version(JS 7 + 根 pyproject + Python 14 成员);
#   2) CHANGELOG.md 存在且含 '## 0.1.0' 段;
#   3) nx.json 含 release 配置(conventionalCommits 与 tagPrefix);
#   4) Python 解释器下限一致(根 pyproject + 14 成员 = `>=3.12,<4`,.python-version = 3.12)。
# 任一不满足退出非 0。
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT"

FAILURES=0

# 版本单一真源:根 package.json 的 version。nx release 做 conventional-commits
# 升版时它先变,其余 21 处必须跟随;不再硬编码某个版本号(否则首次真实发版即红)。
EXPECTED=$(node -e "process.stdout.write(require('./package.json').version || '')")
if [ -z "$EXPECTED" ]; then
  echo '[FAIL] 根 package.json 缺少 version 字段'
  exit 1
fi

# 1) 版本字段逐处断言
JS_FILES=(
  package.json
  apps/web/package.json
  apps/site/package.json
  apps/blog/package.json
  apps/desktop/package.json
  packages/design/package.json
  tools/eslint-config/package.json
)
for f in "${JS_FILES[@]}"; do
  actual=$(node -e "process.stdout.write(require('./$f').version || '')")
  if [ "$actual" != "$EXPECTED" ]; then
    echo "[FAIL] $f version=$actual (期望 $EXPECTED)"
    FAILURES=$((FAILURES + 1))
  fi
done

PY_FILES=(
  pyproject.toml
  packages/common/pyproject.toml
  packages/database/pyproject.toml
  packages/events/pyproject.toml
  packages/evalkit/pyproject.toml
  services/agent-orchestrator/pyproject.toml
  services/llm-gateway/pyproject.toml
  services/connector-service/pyproject.toml
  services/knowledge-service/pyproject.toml
  services/account-service/pyproject.toml
  services/workspace-service/pyproject.toml
  services/tool-service/pyproject.toml
  services/eval-service/pyproject.toml
  services/blog-service/pyproject.toml
  services/api-gateway/pyproject.toml
)
for f in "${PY_FILES[@]}"; do
  actual=$(grep -m1 '^version' "$f" | sed 's/version *= *"\([^"]*\)".*/\1/')
  if [ "$actual" != "$EXPECTED" ]; then
    echo "[FAIL] $f version=$actual (期望 $EXPECTED)"
    FAILURES=$((FAILURES + 1))
  fi
done

# 4) Python 解释器下限一致
PY_REQUIRES_EXPECTED='>=3.12,<4'
for f in "${PY_FILES[@]}"; do
  actual=$(grep -m1 '^requires-python' "$f" | sed 's/requires-python *= *"\([^"]*\)".*/\1/')
  if [ "$actual" != "$PY_REQUIRES_EXPECTED" ]; then
    echo "[FAIL] $f requires-python='$actual' (期望 '$PY_REQUIRES_EXPECTED')"
    FAILURES=$((FAILURES + 1))
  fi
done
if ! grep -q '^3\.12' .python-version 2>/dev/null; then
  echo "[FAIL] .python-version 不是 3.12(实际: $(tr -d '\n' < .python-version 2>/dev/null))"
  FAILURES=$((FAILURES + 1))
fi

# 2) CHANGELOG 段存在
if ! grep -q "## $EXPECTED" CHANGELOG.md 2>/dev/null; then
  echo "[FAIL] CHANGELOG.md 缺 '## $EXPECTED' 段"
  FAILURES=$((FAILURES + 1))
fi

# 3) nx.json release 配置存在
if ! node -e "const n=require('./nx.json');const r=n.release||{};process.exit(r.conventionalCommits===true && r.git && r.git.tagPrefix==='v' && r.changelog && r.changelog.workspaceChangelog===true ? 0 : 1)"; then
  echo '[FAIL] nx.json release 配置不完整(需 conventionalCommits/tagPrefix v/workspaceChangelog)'
  FAILURES=$((FAILURES + 1))
fi

echo "== versions 汇总: ${FAILURES} 失败(22 版本字段 + requires-python + CHANGELOG + release 配置) =="
[ "$FAILURES" -eq 0 ]
