#!/usr/bin/env node
/**
 * workspace.mjs —— 工作区卫生检查（原 check-workspace.sh + check-labs.sh）。
 *
 * 八查:
 *   1. 过期文档：不再保留 docs/archive/（归档即删，playbook §12.3）;
 *   2. 文档索引：docs/README.md 必须索引 docs 下所有非归档 md;
 *   3. tracked 生成物：git ls-files 不得出现 dist/out/coverage/reports/.nx/test-output;
 *   4. labs 目录与 README 存在（含状态行），每个 lab 在 labs/README.md 索引登记，
 *      源码不被 git 忽略（artifacts 仍忽略）;
 *   5. labs 单向依赖边界：主仓源码/manifest 不得引用 labs（TS/Python/依赖清单）;
 *   6. Nx 项目图边界：labs 退出主仓 Nx，图中不得出现 labs 项目;
 *   7. labs 独立依赖：每个 lab 自带锁文件，根 workspaces/tsconfig/
 *      pyproject/锁文件不得登记 labs;
 *   8. release 排除 labs。
 *
 * 纯 Node + git；任一失败退出 1。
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

function readJson(file) {
  return JSON.parse(readFileSync(file, 'utf8'));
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

// ── 4. labs 目录与 README ──────────────────────────────────────────────────
console.log('== 检查 4/8: labs 目录 / README / 状态 / 索引 / 忽略规则 ==');
if (!existsSync('labs/README.md')) {
  fail('缺少 labs/README.md（labs 新建项目与生命周期指南）');
} else {
  console.log('  [PASS] labs/README.md 存在');
}
const labsIndexText = existsSync('labs/README.md')
  ? readFileSync('labs/README.md', 'utf8')
  : '';
const labDirNames = readdirSync('labs', { withFileTypes: true })
  .filter((entry) => entry.isDirectory())
  .map((entry) => entry.name)
  .sort();
for (const slug of labDirNames) {
  const readmePath = join('labs', slug, 'README.md');
  if (!existsSync(readmePath)) {
    fail(`labs/${slug}/ 缺少 README.md（目标/状态/结论/运行方式）`);
    continue;
  }
  const readmeText = readFileSync(readmePath, 'utf8');
  if (!/(?:状态|status)\s*[:：]\s*(active|paused|archived)/i.test(readmeText)) {
    fail(`labs/${slug}/README.md 缺少状态行（状态：active|paused|archived）`);
  }
  if (!labsIndexText.includes('`' + slug + '`')) {
    fail(`labs/README.md 索引缺少 ${slug}（补一行：slug/主题/状态/文章/去向）`);
  }
}
if (labDirNames.length > 0) {
  console.log(
    `  [PASS] 已检查 ${labDirNames.length} 个 lab 的 README/状态/索引`,
  );
}
const isIgnored = (path) => {
  try {
    git(['check-ignore', '-q', '--', path]);
    return true;
  } catch {
    return false;
  }
};
if (isIgnored('labs/README.md') || isIgnored('labs/example/src/index.ts')) {
  fail('labs 源码仍被 .gitignore 忽略；只应忽略 labs/*/artifacts/');
} else {
  console.log('  [PASS] labs 源码未被忽略');
}
if (!isIgnored('labs/example/artifacts/demo.png')) {
  fail('labs/*/artifacts/ 未被忽略；请在根 .gitignore 保留忽略规则');
} else {
  console.log('  [PASS] labs/*/artifacts/ 仍被忽略');
}

// ── 5. labs 单向依赖边界 ───────────────────────────────────────────────────
console.log('== 检查 5/8: labs 单向依赖边界（主仓不得引用 labs）==');
const sourceFiles = [
  ...new Set(
    git([
      'ls-files',
      '--cached',
      '--others',
      '--exclude-standard',
      '--',
      'apps',
      'packages',
      'services',
      'tools',
      'evals',
    ])
      .split('\n')
      .filter(Boolean),
  ),
].filter((file) => existsSync(file));

const tsExtRe = /\.(?:[cm]?[jt]sx?)$/;
const tsImportRes = [
  /\bfrom\s+['"]([^'"]+)['"]/g,
  /\bimport\s*\(\s*['"]([^'"]+)['"]\s*\)/g,
  /\brequire\s*\(\s*['"]([^'"]+)['"]\s*\)/g,
  /^\s*import\s+['"]([^'"]+)['"]/gm,
];
const pyImportRe = /^\s*(?:from|import)\s+([A-Za-z0-9_.]+)/gm;
const isLabSpecifier = (spec) =>
  spec.startsWith('@beauty/lab-') || /(^|\/)labs(\/|$)/.test(spec);
const isLabPythonModule = (mod) =>
  mod === 'labs' || mod.startsWith('labs.') || mod.startsWith('lab_');

for (const file of sourceFiles) {
  const text = readFileSync(file, 'utf8');
  if (tsExtRe.test(file)) {
    const specifiers = new Set();
    for (const re of tsImportRes) {
      re.lastIndex = 0;
      for (const match of text.matchAll(re)) specifiers.add(match[1]);
    }
    for (const spec of specifiers) {
      if (isLabSpecifier(spec)) {
        fail(`${file} 引用了 labs 模块: ${spec}`);
      }
    }
  } else if (file.endsWith('.py')) {
    pyImportRe.lastIndex = 0;
    for (const match of text.matchAll(pyImportRe)) {
      if (isLabPythonModule(match[1])) {
        fail(`${file} 引用了 labs 模块: ${match[1]}`);
      }
    }
  }
}

const manifestJsonFiles = [
  'package.json',
  ...sourceFiles.filter((file) => file.endsWith('package.json')),
];
for (const file of [...new Set(manifestJsonFiles)]) {
  if (!existsSync(file)) continue;
  const pkg = readJson(file);
  for (const section of [
    'dependencies',
    'devDependencies',
    'peerDependencies',
    'optionalDependencies',
  ]) {
    for (const [name, value] of Object.entries(pkg[section] ?? {})) {
      if (
        name.startsWith('@beauty/lab-') ||
        /(^|\/)labs(\/|$)/.test(String(value))
      ) {
        fail(`${file} 的 ${section} 引用了 labs: ${name}`);
      }
    }
  }
}

// 根 pyproject.toml 与各业务项目/包的依赖清单都不得引用 labs。
const manifestPyFiles = [
  'pyproject.toml',
  ...sourceFiles.filter((file) => file.endsWith('pyproject.toml')),
];
const pyLabRefRe = /(?:^|[^A-Za-z0-9_-])(?:["']?lab-[a-z0-9][a-z0-9-]*|labs\/)/;
for (const file of [...new Set(manifestPyFiles)]) {
  if (!existsSync(file)) continue;
  const lines = readFileSync(file, 'utf8').split(/\r?\n/);
  for (const line of lines) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith('#')) continue;
    if (pyLabRefRe.test(trimmed)) {
      fail(`${file} 引用了 labs 依赖: ${trimmed}`);
    }
  }
}
console.log('  [PASS] 主仓源码与依赖清单未引用 labs');

// ── 6. Nx 项目图边界 ───────────────────────────────────────────────────────
console.log('== 检查 6/8: Nx 项目图不得包含 labs 项目 ==');
const nxBin = join(root, 'node_modules', 'nx', 'dist', 'bin', 'nx.js');
if (!existsSync(nxBin)) {
  fail('缺少 node_modules/nx；请先执行 npm install 再运行本检查');
} else {
  const dir = mkdtempSync(join(tmpdir(), 'nx-graph-labs-'));
  const graphFile = join(dir, 'graph.json');
  try {
    execFileSync(process.execPath, [nxBin, 'graph', '--file=' + graphFile], {
      stdio: 'ignore',
    });
    const graph = JSON.parse(readFileSync(graphFile, 'utf8')).graph ?? {
      nodes: {},
      dependencies: {},
    };
    const roots = new Map(
      Object.values(graph.nodes ?? {}).map((node) => [
        node.name,
        node?.data?.root ?? '',
      ]),
    );
    const inLabs = (name) => {
      const nodeRoot = roots.get(name) ?? '';
      return nodeRoot === 'labs' || nodeRoot.startsWith('labs/');
    };
    const labsNodes = [...roots.entries()].filter(
      ([, nodeRoot]) => nodeRoot === 'labs' || nodeRoot.startsWith('labs/'),
    );
    for (const [name, nodeRoot] of labsNodes) {
      fail(
        `Nx 项目图包含 labs 项目 ${name}（${nodeRoot}）；labs 应退出主仓 Nx 图`,
      );
    }
    const allDeps = Object.values(graph.dependencies ?? {}).flat();
    const bad = allDeps.filter(
      (dep) => !inLabs(dep.source) && inLabs(dep.target),
    );
    if (bad.length > 0) {
      for (const dep of bad) {
        fail(`主仓项目 ${dep.source} 依赖了 labs 项目 ${dep.target}`);
      }
    } else if (labsNodes.length === 0) {
      console.log('  [PASS] Nx 项目图无 labs 项目');
    }
  } catch {
    fail('Nx 图生成失败；检查根 nx.json 与各主仓项目的 project 配置');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

// ── 7. labs 独立依赖与根登记隔离 ───────────────────────────────────────────
console.log('== 检查 7/8: labs 独立依赖（自带锁文件）与根登记隔离 ==');
const rootPkg = readJson('package.json');
const rootPyText = readFileSync('pyproject.toml', 'utf8');
const rootTsconfig = readJson('tsconfig.json');

const rootWorkspaces = rootPkg.workspaces ?? [];
if (rootWorkspaces.some((pattern) => /(^|\/)labs(\/\*)?$/.test(pattern))) {
  fail(
    `根 package.json workspaces 不得包含 labs: ${rootWorkspaces.join(', ')}`,
  );
}

const rootTsRefs = (rootTsconfig.references ?? []).map((ref) =>
  String(ref.path ?? ''),
);
for (const ref of rootTsRefs) {
  if (/(^|\/)labs(\/|$)/.test(ref)) {
    fail(`根 tsconfig.json references 不得包含 labs: ${ref}`);
  }
}

const membersBlock =
  /\[tool\.uv\.workspace\][\s\S]*?members\s*=\s*\[([\s\S]*?)\]/;
const pyMembers = [
  ...(membersBlock.exec(rootPyText)?.[1] ?? '').matchAll(/"([^"]+)"/g),
].map((match) => match[1]);
const depsBlock = /\[project\][\s\S]*?dependencies\s*=\s*\[([\s\S]*?)\]/;
const pyDeps = [
  ...(depsBlock.exec(rootPyText)?.[1] ?? '').matchAll(/"([^"]+)"/g),
].map((match) => match[1]);
const pySources = [
  ...rootPyText.matchAll(/^\[tool\.uv\.sources\.([A-Za-z0-9_-]+)\]\s*$/gm),
].map((match) => match[1]);
for (const entry of [...pyMembers, ...pyDeps, ...pySources]) {
  if (entry.includes('labs') || /^lab-/.test(entry)) {
    fail(`根 pyproject.toml 不得登记 labs: ${entry}`);
  }
}

const nxIgnoreText = existsSync('.nxignore')
  ? readFileSync('.nxignore', 'utf8')
  : '';
if (!/^\s*labs(?:\/\*\*)?\s*$/m.test(nxIgnoreText)) {
  fail('.nxignore 缺少 labs/**（labs 不进入 Nx 项目图）');
}

// 根锁文件不得混入 labs 依赖
if (existsSync('package-lock.json')) {
  const lock = readJson('package-lock.json');
  const badKeys = Object.entries(lock.packages ?? {})
    .filter(
      ([key, value]) =>
        key.startsWith('labs/') ||
        key.includes('@beauty/lab-') ||
        String(value?.name ?? '').startsWith('@beauty/lab-'),
    )
    .map(([key]) => key);
  const badDeps = Object.keys(lock.dependencies ?? {}).filter((name) =>
    name.startsWith('@beauty/lab-'),
  );
  for (const key of [...new Set([...badKeys, ...badDeps])]) {
    fail(`根 package-lock.json 不得包含 labs 依赖: ${key}`);
  }
}
if (existsSync('uv.lock')) {
  const uvLockText = readFileSync('uv.lock', 'utf8');
  if (/^name = "lab-[a-z0-9][a-z0-9-]*"/m.test(uvLockText)) {
    fail('根 uv.lock 不得包含 lab-* 包');
  }
  if (/labs\//.test(uvLockText)) {
    fail('根 uv.lock 不得包含 labs/ 路径来源');
  }
}

const labDirs = readdirSync('labs', { withFileTypes: true })
  .filter((entry) => entry.isDirectory())
  .map((entry) => entry.name)
  .sort();
const lockIgnored = (path) => {
  try {
    git(['check-ignore', '-q', '--', path]);
    return true;
  } catch {
    return false;
  }
};
for (const slug of labDirs) {
  const dir = join('labs', slug);
  if (existsSync(join(dir, 'package.json'))) {
    const pkg = readJson(join(dir, 'package.json'));
    if (pkg.private !== true) fail(`${dir}/package.json 必须 private: true`);
    if (!/^@beauty\/lab-[a-z0-9][a-z0-9-]*$/.test(String(pkg.name ?? ''))) {
      fail(`${dir}/package.json name 必须为 @beauty/lab-<slug>`);
    }
    if ((pkg.nx?.tags ?? []).includes('scope:labs')) {
      fail(
        `${dir}/package.json 不得再声明 nx.tags scope:labs（labs 已退出 Nx）`,
      );
    }
    if (!existsSync(join(dir, 'package-lock.json'))) {
      fail(
        `${dir}/ 缺少独立锁文件 package-lock.json（在 lab 目录执行 npm install）`,
      );
    } else if (lockIgnored(join(dir, 'package-lock.json'))) {
      fail(`${dir}/package-lock.json 被忽略，锁文件必须入库`);
    }
    if (!existsSync(join(dir, 'tsconfig.json'))) {
      fail(`${dir}/ 缺少独立 tsconfig.json`);
    } else {
      const tsText = readFileSync(join(dir, 'tsconfig.json'), 'utf8');
      if (/"extends"\s*:\s*"[^"]*tsconfig\.base\.json"/.test(tsText)) {
        fail(`${dir}/tsconfig.json 不得 extends 根 tsconfig.base.json`);
      }
    }
  }
  if (existsSync(join(dir, 'pyproject.toml'))) {
    const pyText = readFileSync(join(dir, 'pyproject.toml'), 'utf8');
    const name = /^name\s*=\s*"([^"]+)"/m.exec(pyText)?.[1] ?? '';
    if (!/^lab-[a-z0-9][a-z0-9-]*$/.test(name)) {
      fail(`${dir}/pyproject.toml name 必须为 lab-<slug>`);
    }
    if (!existsSync(join(dir, 'uv.lock'))) {
      fail(
        `${dir}/ 缺少独立锁文件 uv.lock（在 lab 目录执行 uv lock / uv sync）`,
      );
    } else if (lockIgnored(join(dir, 'uv.lock'))) {
      fail(`${dir}/uv.lock 被忽略，锁文件必须入库`);
    }
  }
}
console.log(
  `  [PASS] 已检查 ${labDirs.length} 个 labs 项目目录的独立依赖与根隔离`,
);

// ── 8. release 排除 labs ───────────────────────────────────────────────────
console.log('== 检查 8/8: release 配置排除 labs ==');
const nxConfig = readJson('nx.json');
const releaseProjects = nxConfig.release?.projects ?? [];
for (const pattern of ['!@beauty/lab-*', '!lab-*']) {
  if (!releaseProjects.includes(pattern)) {
    fail(`nx.json release.projects 缺少 ${pattern}（labs 不应进入发布）`);
  }
}
console.log('  [PASS] release 已排除 labs 项目');

console.log('== workspace 汇总: ' + failures + ' 项失败 ==');
process.exit(failures === 0 ? 0 : 1);
