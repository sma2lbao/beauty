#!/usr/bin/env node
/**
 * docs-drift.cjs —— 文档与代码事实漂移门禁（docs.mjs 第 3 项）。
 *
 * 文档里的"事实"必须能从代码/配置机械核对，否则会在重构后静默过期。
 * 本脚本只校验可判定的单一真源，不评审文风：
 *
 *   1. 服务端口：AGENTS.md 项目表、architecture.md 服务表、local-dev.md 端口表、
 *      AGENTS.md 的 serve 注释，全部对齐 scripts/services.json（端口真源）；
 *   2. Python 覆盖率阈值：AGENTS.md 的清单对齐各 pyproject.toml 的 --cov-fail-under；
 *   3. CI 规模：AGENTS.md 的 job 总数与各 matrix 数量对齐（含动态 Python 矩阵） .github/workflows/ci.yml；
 *   4. 前端业务域数量：AGENTS.md 与 apps/web/README.md 对齐 apps/web/src/features 目录数；
 *   5. 版本字段数量：AGENTS.md 对齐 scripts/checks/versions.mjs 的断言清单；
 *   6. 已删除路径：现行文档不得再引用（如 packages/console-ui）；
 *   7. 工程文档里的仓库路径必须存在（apps/ packages/ tools/ deploy/ 与
 *      services/<已知服务>/ 开头的完整路径；允许 .ts/.tsx 等扩展名互换）。
 *
 * 约定：这里只检查"当前事实型"工程文档。archive/、gap-2026-10/、
 * refactoring/rfc|retro|verification|baseline（时点快照）与设计文档的
 * 实施记录不做路径校验——它们记录当时状态，改动反而破坏历史。
 */
'use strict';

const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..', '..');
process.chdir(ROOT);

const problems = [];
function fail(msg) {
  problems.push(msg);
}
function read(file) {
  return fs.readFileSync(file, 'utf8');
}
function exists(p) {
  try {
    fs.accessSync(p);
    return true;
  } catch {
    return false;
  }
}
function listDirs(dir) {
  if (!exists(dir)) return [];
  return fs
    .readdirSync(dir, { withFileTypes: true })
    .filter((e) => e.isDirectory())
    .map((e) => e.name)
    .sort();
}

// ── 1. 服务清单：scripts/services.json 是真源 ─────────────────────────────
const manifest = JSON.parse(read('scripts/services.json'));
const servicePorts = new Map(
  manifest.services.map((service) => [
    service.name,
    { port: String(service.port), health: service.health },
  ]),
);
if (servicePorts.size !== 11) {
  fail(
    'scripts/services.json 解析出 ' +
      servicePorts.size +
      ' 个服务，期望 11 个（清单可能不完整）',
  );
}

// 清单必须与各服务 project.json 的 serve target 一致（端口 + 入口模块），
// 否则 dev.sh 的健康检查与真实启动会对不上。
for (const service of manifest.services) {
  const projectJson = JSON.parse(
    read('services/' + service.name + '/project.json'),
  );
  const command = projectJson?.targets?.serve?.options?.command ?? '';
  const portMatch = /--port (\d{4})/.exec(command);
  if (!portMatch) {
    fail('services/' + service.name + '/project.json 的 serve 缺 --port');
  } else if (portMatch[1] !== String(service.port)) {
    fail(
      'services.json 中 ' +
        service.name +
        ' 端口 ' +
        service.port +
        ' 与 project.json 的 ' +
        portMatch[1] +
        ' 不一致',
    );
  }
  if (!command.includes(service.module + '.main:app')) {
    fail(
      'services.json 中 ' +
        service.name +
        ' 模块 ' +
        service.module +
        ' 与 project.json 的 serve 入口不一致',
    );
  }
}

const agentsMd = read('AGENTS.md');
for (const [svc, info] of servicePorts) {
  const rowRe = new RegExp('^\\| \x60services/' + svc + '\x60[^\\n]*$', 'm');
  const row = rowRe.exec(agentsMd);
  if (!row) {
    fail(
      'AGENTS.md 项目表缺服务 ' +
        svc +
        '（services.json 端口 ' +
        info.port +
        '）',
    );
  } else if (!row[0].includes(':' + info.port)) {
    fail(
      'AGENTS.md 项目表 ' +
        svc +
        ' 端口与 services.json 不一致（期望 :' +
        info.port +
        '）',
    );
  }
  const serveRe = new RegExp(
    '^npx nx run ' + svc + ':serve\\s+#[^\\n]*:(\\d{4})',
    'm',
  );
  const serve = serveRe.exec(agentsMd);
  if (serve && serve[1] !== info.port) {
    fail(
      'AGENTS.md serve 注释 ' +
        svc +
        ' 端口 ' +
        serve[1] +
        '，services.json 是 ' +
        info.port,
    );
  }
}

const archMd = read('docs/architecture.md');
for (const [svc, info] of servicePorts) {
  const rowRe = new RegExp(
    '^\\| (?:services/)?' + svc + '\\s+\\| 容器 :(\\d{4})',
    'm',
  );
  const row = rowRe.exec(archMd);
  if (!row) {
    fail('docs/architecture.md 服务表缺 ' + svc + ' 的「容器 :端口」行');
  } else if (row[1] !== info.port) {
    fail(
      'docs/architecture.md 中 ' +
        svc +
        ' 端口 ' +
        row[1] +
        '，services.json 是 ' +
        info.port,
    );
  }
}

const localDevMd = read('docs/local-dev.md');
for (const [svc, info] of servicePorts) {
  const rowRe = new RegExp('^\\| ' + svc + '\\s+\\| (\\d{4}) ', 'm');
  const row = rowRe.exec(localDevMd);
  if (!row) {
    fail('docs/local-dev.md 端口表缺 ' + svc);
  } else if (row[1] !== info.port) {
    fail(
      'docs/local-dev.md 中 ' +
        svc +
        ' 端口 ' +
        row[1] +
        '，services.json 是 ' +
        info.port,
    );
  }
}

// ── 2. Python 覆盖率阈值 ──────────────────────────────────────────────────
const covLine = /覆盖率阈值:Python \d+ 个项目[^\n]*/.exec(agentsMd);
if (!covLine) {
  fail('AGENTS.md 找不到「覆盖率阈值:Python N 个项目…」清单');
} else {
  const documented = new Map();
  for (const m of covLine[0].matchAll(/([a-z][a-z0-9-]+) (\d+)(?= \/|\)|;)/g)) {
    documented.set(m[1], m[2]);
  }
  const pyProjects = listDirs('services')
    .map((d) => 'services/' + d)
    .concat(listDirs('packages').map((d) => 'packages/' + d))
    .filter((d) => exists(path.join(d, 'pyproject.toml')));
  for (const dir of pyProjects) {
    // 文档里服务名习惯省略 -service 后缀（connector 91），两种写法都接受
    const dirName = path.basename(dir);
    const name = documented.has(dirName)
      ? dirName
      : dirName.replace(/-service$/, '');
    const cfg = read(path.join(dir, 'pyproject.toml'));
    const m = /--cov-fail-under=(\d+)/.exec(cfg);
    if (!m) {
      fail(
        dir +
          '/pyproject.toml 没有 --cov-fail-under（AGENTS.md 声称每个项目都有）',
      );
      continue;
    }
    if (!documented.has(name)) {
      fail(
        'AGENTS.md 覆盖率清单缺 ' + name + '（pyproject 阈值 ' + m[1] + '）',
      );
    } else if (documented.get(name) !== m[1]) {
      fail(
        'AGENTS.md 覆盖率 ' +
          name +
          '=' +
          documented.get(name) +
          '，pyproject 是 ' +
          m[1],
      );
    }
  }
}

// ── 3. CI 规模 ────────────────────────────────────────────────────────────
const ciYml = read('.github/workflows/ci.yml');
const jobsBlock = ciYml.slice(ciYml.indexOf('\njobs:'));
const jobNames = [...jobsBlock.matchAll(/^  ([a-z0-9-]+):$/gm)].map(
  (m) => m[1],
);
const documentedJobs = /共 (\d+) job/.exec(agentsMd);
if (!documentedJobs) {
  fail('AGENTS.md 找不到「共 N job」的 CI 规模描述');
} else if (Number(documentedJobs[1]) !== jobNames.length) {
  fail(
    'AGENTS.md 说 CI 共 ' +
      documentedJobs[1] +
      ' job，ci.yml 实际 ' +
      jobNames.length +
      ' 个',
  );
}

function matrixCount(startMarker, endMarker, what) {
  const start = ciYml.indexOf(startMarker);
  const end = ciYml.indexOf(endMarker, start + 1);
  if (start < 0 || end < 0) {
    fail(
      'ci.yml 找不到 ' +
        startMarker +
        ' ~ ' +
        endMarker +
        ' 区段（' +
        what +
        '）',
    );
    return null;
  }
  return { seg: ciYml.slice(start, end), end };
}

// Python 项目数 = 服务清单 + packages 下有 pyproject 的共享库。
// python-lint 合并为单 job run-many，python-test 仍为 fromJSON(setup.python_projects)
// 动态矩阵；硬编码列表不存在时用这个口径与文档里的 ×N 对齐。
function pythonProjectCount() {
  const services = JSON.parse(read('scripts/services.json')).services.length;
  const packages = listDirs('packages').filter((name) =>
    exists('packages/' + name + '/pyproject.toml'),
  ).length;
  return services + packages;
}

function matrixSize(seg) {
  const literal = /project:\s*\n\s*\[([\s\S]*?)\]/.exec(seg);
  if (literal) {
    return literal[1]
      .split(',')
      .map((item) => item.trim())
      .filter(Boolean).length;
  }
  if (
    /project:\s*\$\{\{\s*fromJSON\(needs\.setup\.outputs\.python_projects\)/.test(
      seg,
    )
  ) {
    return pythonProjectCount();
  }
  return -1;
}

const lint = matrixCount('python-lint:', 'python-test:', 'python-lint job');
if (lint) {
  if (/^\s+matrix:$/m.test(lint.seg)) {
    fail('ci.yml 的 python-lint 已合并为单 job run-many，不应再声明 matrix');
  }
  if (!/run-many -t lint/.test(lint.seg)) {
    fail(
      'ci.yml 的 python-lint 缺少 nx run-many -t lint（合并 job 的唯一执行方式）',
    );
  }
  if (/python-lint×\d+/.test(agentsMd)) {
    fail('AGENTS.md 仍把 python-lint 写成 ×N 矩阵，但 ci.yml 已合并为单 job');
  }
  if (process.env.DOC_DRIFT_VERBOSE) console.log('python-lint merged = true');
}

const test = matrixCount('python-test:', 'lock-check:', 'python-test matrix');
if (test) {
  const n = matrixSize(test.seg);
  const doc = /python-test×(\d+)/.exec(agentsMd);
  if (n < 0) fail('ci.yml 的 python-test matrix 解析失败');
  else if (doc && Number(doc[1]) !== n)
    fail('AGENTS.md 说 python-test×' + doc[1] + '，ci.yml 实际 ' + n);
}

const alembic = matrixCount(
  'alembic-check:',
  'docker-build:',
  'alembic-check services',
);
if (alembic) {
  if (/^\s+matrix:$/m.test(alembic.seg)) {
    fail('ci.yml 的 alembic-check 已合并为单 job，不应再声明 matrix');
  }
  const n = (
    alembic.seg.match(/^\s+[a-z][a-z0-9-]+:[A-Z0-9_]+__DATABASE_URL\s*$/gm) ||
    []
  ).length;
  const doc = /alembic-check(?:×(\d+)|\(单 job 并行 (\d+) 服务)/.exec(agentsMd);
  if (n < 1) fail('ci.yml 的 alembic-check 服务清单解析失败');
  else if (!doc)
    fail('AGENTS.md 缺少 alembic-check 的服务数描述（单 job 并行 N 服务）');
  else {
    const documented = Number(doc[1] ?? doc[2]);
    if (documented !== n)
      fail(
        'AGENTS.md 说 alembic-check 覆盖 ' +
          documented +
          ' 个服务，ci.yml 实际 ' +
          n,
      );
  }
}

// ── 4. 前端业务域数量 ─────────────────────────────────────────────────────
const featureDirs = listDirs('apps/web/src/features');
const agentsDomain = /\((\d+) 个域/.exec(agentsMd);
if (!agentsDomain) fail('AGENTS.md 找不到「(N 个域」描述');
else if (Number(agentsDomain[1]) !== featureDirs.length) {
  fail(
    'AGENTS.md 说 ' +
      agentsDomain[1] +
      ' 个业务域，apps/web/src/features 实际 ' +
      featureDirs.length +
      ' 个',
  );
}
const webReadme = read('apps/web/README.md');
const webDomain = /业务域（(\d+) 个）/.exec(webReadme);
if (!webDomain) fail('apps/web/README.md 找不到「业务域（N 个）」描述');
else if (Number(webDomain[1]) !== featureDirs.length) {
  fail(
    'apps/web/README.md 说 ' +
      webDomain[1] +
      ' 个业务域，实际 ' +
      featureDirs.length +
      ' 个',
  );
}

// ── 5. 版本字段数量 ───────────────────────────────────────────────────────
const versionsJs = read('scripts/checks/versions.mjs');
function arrayLen(name) {
  const block = new RegExp('const ' + name + ' = \\[([\\s\\S]*?)\\];').exec(
    versionsJs,
  );
  if (!block) return -1;
  return (block[1].match(/^\s*'[^']+'/gm) || []).length;
}
const jsCount = arrayLen('jsFiles');
const pyCount = arrayLen('pyFiles');
const totalVersions = jsCount + pyCount;
const docVersions = /(\d+) 处版本字段/.exec(agentsMd);
if (!docVersions) fail('AGENTS.md 找不到「N 处版本字段」描述');
else if (Number(docVersions[1]) !== totalVersions) {
  fail(
    'AGENTS.md 说 ' +
      docVersions[1] +
      ' 处版本字段，versions.mjs 实际 ' +
      totalVersions +
      ' 处（JS ' +
      jsCount +
      ' + Python ' +
      pyCount +
      '）',
  );
}
const jsVersions = /断言: 1\) (\d+) 处版本字段/.exec(versionsJs);
if (jsVersions && Number(jsVersions[1]) !== totalVersions) {
  fail(
    'versions.mjs 头部说 ' +
      jsVersions[1] +
      ' 处版本字段，数组实际 ' +
      totalVersions +
      ' 处',
  );
}

// ── 6. 已删除路径：现行文档不得再引用 ─────────────────────────────────────
const liveDocs = ['README.md', 'AGENTS.md'];
function walkDocs(dir, out) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      walkDocs(p, out);
    } else if (entry.name.endsWith('.md')) {
      out.push(p);
    }
  }
  return out;
}
const docsFiles = walkDocs('docs', []);
const readmeFiles = [];
for (const base of ['apps', 'packages', 'services', 'deploy']) {
  for (const dir of listDirs(base)) {
    const p = path.join(base, dir, 'README.md');
    if (exists(p)) readmeFiles.push(p);
  }
}
// 时点快照（重构 RFC·复盘·基线）只记录当时状态，不做现状校验
const snapshotDocs = [
  /^docs\/refactoring\/(baseline\.md|rfc\/|retro\/|verification\/|roadmap\.md)/,
];
function isSnapshot(file) {
  return snapshotDocs.some((re) => re.test(file.replace(/\\/g, '/')));
}

const forbidden = [
  {
    pattern: /(packages\/console-ui|@beauty\/console-ui)/,
    why: 'packages/console-ui 已删除（W6 收敛进 apps/web/src/components/console 与 packages/design）',
  },
];
for (const file of liveDocs.concat(docsFiles, readmeFiles)) {
  if (isSnapshot(file)) continue; // 时点快照：记录当时路径，不做现状校验
  const text = read(file);
  for (const item of forbidden) {
    if (item.pattern.test(text)) {
      const lines = text
        .split('\n')
        .map((line, i) => [i + 1, line])
        .filter(([, line]) => item.pattern.test(line))
        .map(([n]) => n);
      fail(file + ':' + lines.join(',') + ' 仍引用已删除路径：' + item.why);
    }
  }
}

// ── 7. 工程文档里的仓库路径必须存在 ───────────────────────────────────────
const engineeringDocs = new Set([
  'README.md',
  'AGENTS.md',
  'docs/README.md',
  'docs/architecture.md',
  'docs/local-dev.md',
  'docs/contracts/README.md',
  'docs/operations/README.md',
  'docs/guides/add-a-service.md',
  'docs/guides/add-a-tool.md',
  'docs/guides/add-a-migration.md',
  'docs/operations/security.md',
  'docs/operations/observability.md',
  'docs/operations/release.md',
]);
for (const f of readmeFiles) engineeringDocs.add(f);
for (const f of walkDocs('deploy', [])) engineeringDocs.add(f);

const serviceDirs = new Set(listDirs('services'));
// 构建产物目录名：文档可以引用（说明产物落在哪），但不要求产物存在。
const GEN_DIRS = new Set(['out', 'dist', 'build', 'test-output', 'doc_build']);
const extFallbacks = {
  '.ts': ['.tsx', '.js'],
  '.tsx': ['.ts', '.js'],
  '.js': ['.mjs', '.cjs', '.ts'],
  '.mjs': ['.js', '.cjs'],
};
const pathRe =
  /(?:^|[\s\x60(（\["'])((?:apps|packages|tools|deploy)\/[A-Za-z0-9_./-]+|services\/[a-z][a-z0-9-]*\/[A-Za-z0-9_./-]+)/g;
for (const file of engineeringDocs) {
  const text = read(file);
  for (const m of text.matchAll(pathRe)) {
    let p = m[1].replace(/[.,;:)\]}"']+$/, '');
    if (!p || /[*<>{}]/.test(p)) continue;
    const base = path.basename(p);
    if (
      base.startsWith('.env') ||
      base === '.sops.yaml' ||
      base.endsWith('.override.yml')
    )
      continue; // 运行期生成/可选的本地文件
    // 分层 env 与 SOPS 密文由运维生成（env.enc/ 可选、env/ 被 .gitignore）
    if (/^deploy\/tencent\/env(\.enc)?(\/|$)/.test(p)) continue;
    // 构建产物目录（在 .gitignore 内，干净检出必然不存在）：out / dist / build / test-output / doc_build
    if (p.split('/').some((seg) => GEN_DIRS.has(seg))) continue;
    if (p.startsWith('services/')) {
      const svc = p.split('/')[1];
      if (!serviceDirs.has(svc)) continue; // 模块相对路径（如 services/run.py），不是仓库路径
    }
    if (p.startsWith('tools/')) {
      const tool = p.split('/')[1];
      if (!listDirs('tools').includes(tool)) continue; // MCP 方法名（tools/list）不是仓库路径
    }
    if (exists(p)) continue;
    const parsed = path.parse(p);
    const swapped = (extFallbacks[parsed.ext] || []).map((ext) =>
      path.join(parsed.dir, parsed.name + ext),
    );
    if (swapped.some((candidate) => exists(candidate))) continue;
    fail(file + ' 引用的路径不存在：' + p);
  }
}

// ── 8. 手写文档不得含 file:line 行号锚点 ──────────────────────────────────
// 行号在重构拆包后必然失效（这轮清理里 catalog.py 拆成 catalog/ 就让 54 处行号全废）。
// 手写文档只写符号名（`registry.py` 的 `TOOLS`），不写行号；生成物由脚本产出、天然同步，不受此限。
// 例外：白名单里的文件（流程文档）允许保留，且必须写明原因。
const LINE_REF_ALLOW = new Set([
  'docs/refactoring-playbook.md', // 流程文档，历史条目保留当时的行号用于复盘
]);
const lineRefRe =
  /[A-Za-z0-9_/.:-]+\.(?:py|ts|tsx|js|mjs|cjs|sh|yml|yaml|sql|toml|json):\d+/g;
for (const file of liveDocs.concat(docsFiles, readmeFiles)) {
  if (isSnapshot(file)) continue; // 时点快照：记录当时行号，不改
  const norm = file.replace(/\\/g, '/');
  if (norm.startsWith('docs/reference/')) continue; // 生成物不受此限
  if (LINE_REF_ALLOW.has(norm)) continue;
  const text = read(file);
  const hits = [];
  for (const m of text.matchAll(lineRefRe)) {
    const line = text.slice(0, m.index).split('\n').length;
    hits.push(line + ':' + m[0]);
  }
  if (hits.length > 0) {
    fail(
      file +
        ' 含 ' +
        hits.length +
        ' 处 file:line 行号锚点（拆包即失效）：' +
        hits.slice(0, 3).join('、') +
        (hits.length > 3 ? ' …' : '') +
        '；改为写符号名（如 `catalog/registry.py` 的 `TOOLS`）',
    );
  }
}
// ── 9. 源码引用的 docs 路径必须存在 ────────────────────────────────────────
// 2026-12 重排把 docs/design/ 拆成 contracts/ 与 operations/ 时，源码注释里
// 310 处 docs/design/*.md 引用一次全断——没有任何门禁发现，是手工 grep 出来的。
// 现在把所有 tracked 代码文件里的 docs/<子路径>.md 引用都校验一遍。
const docRefRe = /docs\/(?:[A-Za-z0-9_-]+\/)*[A-Za-z0-9_.-]+\.md/g;
const codeFiles = [];
for (const base of [
  'services',
  'packages',
  'apps',
  'deploy',
  'scripts',
  'tools',
]) {
  const walk = (dir) => {
    if (!exists(dir)) return;
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const p = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        if (entry.name === 'node_modules' || entry.name === '__pycache__')
          continue;
        walk(p);
      } else if (
        /\.(py|ts|tsx|js|mjs|cjs|sh|ya?ml|toml|mdx|example)$/.test(entry.name)
      ) {
        codeFiles.push(p);
      }
    }
  };
  walk(base);
}
for (const file of codeFiles) {
  const text = read(file);
  for (const m of text.matchAll(docRefRe)) {
    const p = m[0];
    if (exists(p)) continue;
    // 生成物与已删除文档：允许出现在「历史说明」里（文档本身由 check-docs-links 管）
    if (p.startsWith('docs/reference/')) continue;
    const line = text.slice(0, m.index).split('\n').length;
    fail(file + ':' + line + ' 引用的文档不存在：' + p);
  }
}
// ── 汇总 ──────────────────────────────────────────────────────────────────
if (problems.length === 0) {
  console.log(
    '[PASS] doc drift (' +
      servicePorts.size +
      ' 服务端口 / ' +
      featureDirs.length +
      ' 业务域 / ' +
      totalVersions +
      ' 版本字段)',
  );
  process.exit(0);
}
for (const p of problems) console.error('[FAIL] ' + p);
console.error('== doc drift: ' + problems.length + ' 处不一致 ==');
process.exit(1);
