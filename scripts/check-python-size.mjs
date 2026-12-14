#!/usr/bin/env node
/**
 * check-python-size.mjs —— W5 R-45 Python 体量 ratchet(RFC-006 §4 R-45)
 *
 * 判据: services/ 与 packages/ 下所有 .py(排除 migrations/ 与构建产物目录)单文件 ≤500 行;
 *       源文件与测试文件同一口径(W4 R-39a/R-39b 的出口指标)。
 * 例外: 内联白名单(路径 + 基线行数 + 原因)。命中白名单只打 WARN,不计失败;
 *       登记了基线行数的文件一旦继续变长,重新计为违规——基线是"冻结当前债务、只许缩不许涨",
 *       不是免检。拆小到 ≤500 行后删除对应条目。未登记的违规 EXIT 1。
 * 用法: node scripts/check-python-size.mjs
 *
 * 说明: 用 git ls-files --cached --others --exclude-standard 取文件,
 *       这样未提交的新增文件也会被检查(防止拆分过程中漏扫);
 *       行数按物理行统计(与 awk 'END{print NR}' 同口径)。
 */
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const LIMIT = 500;

// ── 例外登记（RFC-006 §5 D1）────────────────────────────────────
// 每条: <仓库相对路径>|<基线行数或 ->|<原因>
//   基线段 = 允许的最大行数（超出即违规）；- = 不做行数约束（结构性例外）。
//   2026-11-30 债务基线：W5 ratchet 落地后，W6 波次自然长大的 15 个文件在此冻结为当日行数，
//   主分支因此不再一路红灯；它们只许缩不许涨，拆分到 ≤500 行后删掉条目。
//   新增条目必须同时写清波次与拆分方向，避免白名单变成垃圾场。
//   基线段按 50 行向上取整（就近取整给仍在改的文件留一个抽屉），超出一个整桶即违规。
const ALLOWLIST = [
  'services/tool-service/helpers/fs_helper.py|-|D1: python3 -c 注入沙箱的单文件 stdlib 脚本,拆分需改执行契约',
  'services/workspace-service/workspace_service/services/sandbox_provider/sandboxd.py|950|B: 2026-11 沙箱 provider 波次;待按 sandboxd 协议/客户端/编排三段拆',
  'services/tool-service/tool_service/api/v1/tools.py|700|B: 内置工具路由;待按 catalog 与 execute 拆',
  'services/agent-orchestrator/tests/test_context_refs.py|650|B: 测试文件;待按上下文引用场景拆成多个文件',
  'services/agent-orchestrator/agent_orchestrator/services/run_recovery.py|600|B: 待按恢复阶段拆分',
  'services/api-gateway/tests/test_mcp_blog.py|600|B: 测试文件;MCP writer 白名单在改,基线按工作区现值冻结;待按工具/鉴权场景拆',
  'services/connector-service/tests/test_github_tools.py|600|B: 测试文件;待按读写工具拆',
  'services/workspace-service/tests/test_sandbox_provider_sandboxd.py|600|B: 测试文件;待按生命周期/隔离拆',
  'services/agent-orchestrator/tests/test_evals.py|550|B: 测试文件;待按 runner/评分拆',
  'services/agent-orchestrator/agent_orchestrator/evals/runner.py|550|B: 待按阶段执行与评分拆',
  'services/workspace-service/workspace_service/services/sandbox_provider/microsandbox.py|550|B: 待与 sandboxd.py 共用协议层',
  'services/agent-orchestrator/tests/test_tool_client_http.py|550|B: 测试文件;待按协议/错误分支拆',
  'packages/common/common/tools.py|550|B: 公共工具库;待按工具类别拆分',
];

const allowed = new Map();
for (const entry of ALLOWLIST) {
  const [path, baseline, ...reasonParts] = entry.split('|');
  allowed.set(path, { baseline, reason: reasonParts.join('|') });
}

const EXCLUDED_SEGMENTS = new Set([
  'migrations',
  '.venv',
  'node_modules',
  'dist',
  'out-tsc',
  '.nx',
  'coverage',
  'reports',
]);

function countPhysicalLines(text) {
  if (text.length === 0) return 0;
  let lines = 0;
  for (let i = 0; i < text.length; i += 1) {
    if (text.charCodeAt(i) === 10) lines += 1;
  }
  if (!text.endsWith('\n')) lines += 1;
  return lines;
}

const listed = execFileSync(
  'git',
  [
    'ls-files',
    '--cached',
    '--others',
    '--exclude-standard',
    '--',
    'services',
    'packages',
  ],
  { cwd: ROOT, encoding: 'utf8' },
);

const files = [...new Set(listed.split(/\r?\n/).filter(Boolean))]
  .filter((file) => file.endsWith('.py'))
  .filter(
    (file) => !file.split('/').some((part) => EXCLUDED_SEGMENTS.has(part)),
  )
  .filter((file) => existsSync(join(ROOT, file)))
  .sort();

console.log(`== Python 体量检查: 单文件 ≤${LIMIT} 行（排除 migrations/）==`);

const violations = [];
const warnings = [];
for (const file of files) {
  const full = join(ROOT, file);
  if (!statSync(full).isFile()) continue;
  const lines = countPhysicalLines(readFileSync(full, 'utf8'));
  if (lines <= LIMIT) continue;
  const entry = allowed.get(file);
  if (!entry) {
    violations.push({ lines, file, label: `${lines} ${file}` });
  } else if (entry.baseline !== '-' && lines > Number(entry.baseline)) {
    violations.push({
      lines,
      file,
      label: `${lines} ${file} (基线 ${entry.baseline},不得继续变长)`,
    });
  } else {
    warnings.push({
      lines,
      file,
      label: `${lines} ${file} (基线 ${entry.baseline}: ${entry.reason})`,
    });
  }
}

console.log(`  扫描 ${files.length} 个 .py 文件（阈值 ${LIMIT}）`);

if (warnings.length > 0) {
  console.log('  [WARN] 白名单/债务基线内超限文件（不阻断）:');
  for (const item of warnings.sort((a, b) => b.lines - a.lines)) {
    console.log(`    ${item.label}`);
  }
}

if (violations.length > 0) {
  console.log(`  [违规] 超过 ${LIMIT} 行:`);
  for (const item of violations.sort((a, b) => b.lines - a.lines)) {
    console.log(`    ${item.label}`);
  }
  console.log(
    `  [FAIL] ${violations.length} 个文件超限（拆分或按 RFC 登记例外）`,
  );
  process.exit(1);
}

console.log('  [PASS] 无未登记的超限文件');
