#!/usr/bin/env bash
# check-workspace.sh —— W4 R-38 工作区卫生检查（RFC-005 §R-38）
#
# 四查:
#   1. 过期文档: 仓库不再保留 docs/archive/（2026-12-02 起「归档即删」，playbook §12.3）;
#   2. 文档索引: docs/README.md 必须索引 docs 下所有非归档 md（文件名或其父目录
#      的链接出现在索引中即算;docs/README.md 自身除外）;
#   3. 生成物外泄: git ls-files 不得出现 dist/ out/ coverage/ reports/ .nx/
#      test-output/ 路径（例外清单: apps/site|blog/next-env.d.ts —— Next 官方要求提交,
#      .gitignore 注释已说明）。
#   4. labs 围栏: 复用 scripts/check-labs.sh（忽略/无跟踪/Nx/锁文件/workspaces）。
#
# 用法: bash scripts/check-workspace.sh   # 无参数;任一失败 EXIT 1 并列出违规。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

FAILURES=0

# ── 检查 1: 过期文档不再保留副本 ────────────────────────────────────
echo "== 检查 1/4: 过期文档（归档即删）=="
ARCHIVE_TRACKED=$(git ls-files "docs/archive/**/*.md" "docs/archive/*.md" 2>/dev/null | sort -u)
if [ -n "$ARCHIVE_TRACKED" ]; then
  echo "$ARCHIVE_TRACKED" | sed "s/^/  [违规] 仍保留归档副本（2026-12-02 起归档即删，playbook §12.3）: /"
  FAILURES=$((FAILURES + 1))
else
  echo "  [PASS] 无归档副本"
fi

# ── 检查 2: 文档索引覆盖（无孤儿页） ──────────────────────────────
# 判据：docs/ 下每份 md 必须被「另一份 md」引用（文件名出现在其内容里）。
# 这样既有 docs/README.md 总入口，又允许子目录用自己的 README/index 做二级入口。
# 解释器缺失/脚本错误必须显式失败：此前 `|| true` 会让 INDEX_MISSING 为空而假 PASS。
echo "== 检查 2/4: 文档索引覆盖（无孤儿页）=="
if ! INDEX_MISSING=$(python3 -c '
from pathlib import Path

docs = sorted(Path("docs").glob("**/*.md"))
texts = {}
for p in docs:
    texts[str(p)] = p.read_text(encoding="utf-8")
missing = []
for p in docs:
    if str(p) == "docs/README.md":
        continue
    name = p.name
    covered = any(
        name in content for other, content in texts.items() if other != str(p)
    )
    if not covered:
        missing.append(str(p))
if missing:
    print(chr(10).join(missing))
'); then
  echo "  [FAIL] 文档索引检查执行失败（python3 缺失或脚本报错）"
  FAILURES=$((FAILURES + 1))
elif [ -n "$INDEX_MISSING" ]; then
  echo "$INDEX_MISSING" | sed "s/^/  [违规] 未被索引: /"
  FAILURES=$((FAILURES + 1))
else
  echo "  [PASS] 索引覆盖完整"
fi

# ── 检查 3: tracked 生成物 ────────────────────────────────────────
echo "== 检查 3/4: tracked 生成物 =="
# 例外清单: Next.js 官方要求提交 next-env.d.ts（见 .gitignore 注释）
ALLOW_RE="^apps/(site|blog)/next-env\.d\.ts$"
GEN_RE="(^|/)(dist|out|coverage|reports|\.nx|test-output)(/|$)"
LEAKS=$(git ls-files | grep -Ev "$ALLOW_RE" | grep -E "$GEN_RE" || true)
if [ -n "$LEAKS" ]; then
  echo "$LEAKS" | sed "s/^/  [违规] 生成物被跟踪: /"
  FAILURES=$((FAILURES + 1))
else
  echo "  [PASS] 无生成物外泄"
fi

# ── 检查 4: labs 案例围栏 ──────────────────────────────────────────
echo "== 检查 4/4: labs 案例围栏 =="
if LABS_OUT=$(bash scripts/check-labs.sh 2>&1); then
  echo "  [PASS] labs 围栏完整"
else
  echo "$LABS_OUT"
  FAILURES=$((FAILURES + 1))
fi

echo "== 汇总: ${FAILURES} 项失败 =="
if [ "$FAILURES" -gt 0 ]; then
  exit 1
fi
exit 0
