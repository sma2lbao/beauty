#!/usr/bin/env node
/**
 * versions.mjs —— 版本与解释器下限一致性门禁（原 check-versions.sh）。
 *
 * 断言:
 *   1) 23 处版本字段全部 = 根 package.json 的 version（JS 7 + 根 pyproject + Python 14 成员）;
 *   2) CHANGELOG.md 含 `## <version>` 段;
 *   3) nx.json 的 release 配置完整（conventionalCommits / tagPrefix=v / workspaceChangelog）;
 *   4) Python 解释器下限一致（>=3.12,<4 且 .python-version 以 3.12 开头）。
 *
 * 退出码 0/1；输出保持与原 bash 版本一致，便于 CI 日志对照。
 */
import { readFileSync, existsSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const read = (file) => readFileSync(join(root, file), 'utf8');
const readJson = (file) => JSON.parse(read(file));

let failures = 0;
const fail = (message) => {
  console.log('[FAIL] ' + message);
  failures += 1;
};

const expected = String(readJson('package.json').version ?? '');
if (!expected) {
  console.log('[FAIL] 根 package.json 缺少 version 字段');
  process.exit(1);
}

const jsFiles = [
  'package.json',
  'apps/web/package.json',
  'apps/site/package.json',
  'apps/blog/package.json',
  'apps/desktop/package.json',
  'packages/design/package.json',
  'packages/app-utils/package.json',
  'tools/eslint-config/package.json',
];
for (const file of jsFiles) {
  const actual = String(readJson(file).version ?? '');
  if (actual !== expected) {
    fail(file + ' version=' + actual + ' (期望 ' + expected + ')');
  }
}

const pyFiles = [
  'pyproject.toml',
  'packages/common/pyproject.toml',
  'packages/database/pyproject.toml',
  'packages/events/pyproject.toml',
  'packages/evalkit/pyproject.toml',
  'services/agent-orchestrator/pyproject.toml',
  'services/llm-gateway/pyproject.toml',
  'services/connector-service/pyproject.toml',
  'services/knowledge-service/pyproject.toml',
  'services/account-service/pyproject.toml',
  'services/workspace-service/pyproject.toml',
  'services/tool-service/pyproject.toml',
  'services/eval-service/pyproject.toml',
  'services/blog-service/pyproject.toml',
  'services/api-gateway/pyproject.toml',
];

function firstMatch(text, pattern) {
  const match = pattern.exec(text);
  return match ? match[1] : '';
}

for (const file of pyFiles) {
  const actual = firstMatch(read(file), /^version\s*=\s*"([^"]*)"/m);
  if (actual !== expected) {
    fail(file + ' version=' + actual + ' (期望 ' + expected + ')');
  }
}

const requiresExpected = '>=3.12,<4';
for (const file of pyFiles) {
  const actual = firstMatch(read(file), /^requires-python\s*=\s*"([^"]*)"/m);
  if (actual !== requiresExpected) {
    fail(
      file +
        " requires-python='" +
        actual +
        "' (期望 '" +
        requiresExpected +
        "')",
    );
  }
}

const pythonVersion = existsSync(join(root, '.python-version'))
  ? read('.python-version').trim()
  : '';
if (!pythonVersion.startsWith('3.12')) {
  fail('.python-version 不是 3.12(实际: ' + pythonVersion + ')');
}

if (!read('CHANGELOG.md').includes('## ' + expected)) {
  fail("CHANGELOG.md 缺 '## " + expected + "' 段");
}

const release = readJson('nx.json').release ?? {};
const releaseOk =
  release.conventionalCommits === true &&
  release.git &&
  release.git.tagPrefix === 'v' &&
  release.changelog &&
  release.changelog.workspaceChangelog === true;
if (!releaseOk) {
  fail(
    'nx.json release 配置不完整(需 conventionalCommits/tagPrefix v/workspaceChangelog)',
  );
}

console.log(
  '== versions 汇总: ' +
    failures +
    ' 失败(23 版本字段 + requires-python + CHANGELOG + release 配置) ==',
);
process.exit(failures === 0 ? 0 : 1);
