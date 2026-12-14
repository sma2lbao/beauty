#!/usr/bin/env node
/**
 * workspace.mjs —— 工作区卫生检查（原 check-workspace.sh + check-labs.sh）。
 *
 * 六查:
 *   1. 过期文档：不再保留 docs/archive/（归档即删，playbook §12.3）;
 *   2. 文档索引：docs/README.md 必须索引 docs 下所有非归档 md;
 *   3. tracked 生成物：git ls-files 不得出现 dist/out/coverage/reports/.nx/test-output;
 *   4. labs 被忽略;
 *   5. labs 无跟踪文件;
 *   6. Nx 项目图 / 根锁文件 / workspaces / uv members 不含 labs。
 *
 * 纯 Node + git；之前横跨 bash + 内嵌 Python + 内嵌 Node，且 python3 缺失时
 * 会因 `|| true` 假 PASS。任一失败退出 1。
 */
import { execFileSync } from 'node:child_process';
import {
  readFileSync,
  readdirSync,
  existsSync,
  mkdtempSync,
  rmSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
process.chdir(root);

let failures = 0;
const fail = (message) => {
  console.log('  [违规] ' + message);
  failures += 1;
};

function git(args) {
  return execFileSync('git', args, { encoding: 'utf8' }).trim();
}

function walk(dir, out = []) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) walk(path, out);
    else out.push(path);
  }
  return out;
}

// ── 1. 过期文档 ────────────────────────────────────────────────────────────
console.log('== 检查 1/8: 过期文档（归档即删）==');
const archived = git(['ls-files', 'docs/archive/**/*.md', 'docs/archive/*.md'])
  .split('\n')
  .filter(Boolean);
if (archived.length > 0) {
  for (const file of archived) fail('仍保留归档副本: ' + file);
} else {
  console.log('  [PASS] 无归档副本');
}

// ── 2. 文档索引覆盖 ────────────────────────────────────────────────────────
console.log('== 检查 2/8: 文档索引覆盖（无孤儿页）==');
const docs = walk('docs').filter((file) => file.endsWith('.md'));
const texts = new Map();
for (const file of docs) texts.set(file, readFileSync(file, 'utf8'));
const orphans = [];
for (const file of docs) {
  if (file === 'docs/README.md') continue;
  const name = file.split('/').pop();
  const covered = [...texts.entries()].some(
    ([other, text]) => other !== file && text.includes(name),
  );
  if (!covered) orphans.push(file);
}
if (orphans.length > 0) {
  for (const file of orphans) fail('未被索引: ' + file);
} else {
  console.log('  [PASS] 索引覆盖完整');
}

// ── 3. tracked 生成物 ──────────────────────────────────────────────────────
console.log('== 检查 3/8: tracked 生成物 ==');
const allowRe = /^apps\/(site|blog)\/next-env\.d\.ts$/;
const genRe = /(^|\/)(dist|out|coverage|reports|\.nx|test-output)(\/|$)/;
const leaks = git(['ls-files'])
  .split('\n')
  .filter(Boolean)
  .filter((file) => !allowRe.test(file))
  .filter((file) => genRe.test(file));
if (leaks.length > 0) {
  for (const file of leaks) fail('生成物被跟踪: ' + file);
} else {
  console.log('  [PASS] 无生成物外泄');
}

// ── 4. labs 被忽略 ─────────────────────────────────────────────────────────
console.log('== 检查 4/8: labs/ 是否被 git 忽略 ==');
const labsIgnored =
  (() => {
    try {
      git(['check-ignore', '-q', '--', 'labs/']);
      return true;
    } catch {
      return false;
    }
  })() ||
  (() => {
    try {
      git(['check-ignore', '-q', '--', 'labs/.probe']);
      return true;
    } catch {
      return false;
    }
  })();
if (labsIgnored) console.log('  [PASS] labs/ 已被 .gitignore 忽略');
else fail('labs/ 未被忽略;在根 .gitignore 增加 /labs/');

// ── 5. labs 无跟踪文件 ─────────────────────────────────────────────────────
console.log('== 检查 5/8: labs/ 是否有被跟踪文件 ==');
const trackedLabs = git(['ls-files', '--', 'labs']).split('\n').filter(Boolean);
if (trackedLabs.length > 0) {
  for (const file of trackedLabs) fail('已被跟踪: ' + file);
} else {
  console.log('  [PASS] labs/ 无跟踪文件');
}

// ── 6. Nx 项目图 / 锁文件 / workspaces / uv members ────────────────────────
console.log('== 检查 6/8: Nx 项目图是否包含 labs ==');
if (!existsSync('labs')) {
  console.log('  [PASS] labs/ 不存在,无需推断项目');
} else {
  const dir = mkdtempSync(join(tmpdir(), 'nx-graph-labs-'));
  const graphFile = join(dir, 'graph.json');
  try {
    execFileSync(
      process.execPath,
      [
        join(root, 'node_modules', 'nx', 'dist', 'bin', 'nx.js'),
        'graph',
        '--file=' + graphFile,
      ],
      { stdio: 'ignore' },
    );
    const graph = JSON.parse(readFileSync(graphFile, 'utf8')).graph ?? {
      nodes: {},
    };
    const bad = Object.values(graph.nodes ?? {}).filter((node) => {
      const nodeRoot = node?.data?.root ?? '';
      return nodeRoot === 'labs' || nodeRoot.startsWith('labs/');
    });
    if (bad.length > 0) {
      for (const node of bad) fail('Nx 项目图含 labs: ' + node.name);
    } else {
      console.log('  [PASS] Nx 项目图不含 labs');
    }
  } catch {
    fail(
      'Nx 项目图包含 labs 项目,或 Nx 图生成失败;检查 .nxignore 与 labs/ 下的 project.json/tsconfig.json',
    );
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

console.log('== 检查 7/8: 根锁文件是否引用 labs ==');
const lockHit = ['package-lock.json', 'uv.lock'].some(
  (file) =>
    existsSync(file) && /(^|["/])labs\//m.test(readFileSync(file, 'utf8')),
);
if (lockHit) {
  fail('package-lock.json / uv.lock 含 labs 引用;案例依赖必须用自己的锁文件');
} else {
  console.log('  [PASS] 根锁文件无 labs 引用');
}

console.log('== 检查 8/8: 根 workspaces / uv members ==');
const pkg = JSON.parse(readFileSync('package.json', 'utf8'));
const badWorkspaces = (pkg.workspaces ?? []).filter((item) =>
  /(^|\/)labs(\/|$)/.test(item),
);
if (badWorkspaces.length > 0) {
  for (const item of badWorkspaces)
    fail('package.json workspaces 含 labs: ' + item);
} else {
  console.log('  [PASS] package.json workspaces 不含 labs');
}

const pyproject = readFileSync('pyproject.toml', 'utf8');
const membersBlock =
  /\[tool\.uv\.workspace\][\s\S]*?members\s*=\s*\[([\s\S]*?)\]/;
const members = [
  ...(membersBlock.exec(pyproject)?.[1] ?? '').matchAll(/"([^"]+)"/g),
].map((match) => match[1]);
const badMembers = members.filter(
  (member) => member === 'labs' || member.startsWith('labs/'),
);
if (badMembers.length > 0) {
  for (const member of badMembers)
    fail('pyproject.toml uv members 含 labs: ' + member);
} else {
  console.log('  [PASS] pyproject.toml uv members 不含 labs');
}

console.log('== workspace 汇总: ' + failures + ' 项失败 ==');
process.exit(failures === 0 ? 0 : 1);
