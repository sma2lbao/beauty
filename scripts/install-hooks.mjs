#!/usr/bin/env node
/**
 * 安装仓库 git hooks:设置 core.hooksPath=.githooks,并在 POSIX 上补执行位。
 * Windows 上 Git 会用内置 sh 执行 hook,不需要 chmod。
 *
 * npm run hooks:install 传 --ignore-errors 由 prepare 自动调用时静默忽略失败,
 * 不影响 npm install。
 */
import { spawnSync } from 'node:child_process';
import { chmodSync, readdirSync, statSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const ignoreErrors = process.argv.includes('--ignore-errors');
const hooksDir = join(ROOT, '.githooks');

function warn(message) {
  if (!ignoreErrors) console.error(message);
}

let ok = true;

const result = spawnSync('git', ['config', 'core.hooksPath', '.githooks'], {
  cwd: ROOT,
  stdio: ignoreErrors ? 'ignore' : 'inherit',
});
if (result.error || result.status !== 0) {
  warn(
    `设置 core.hooksPath 失败${result.error ? `:${result.error.message}` : ''}`,
  );
  ok = false;
}

if (ok && process.platform !== 'win32') {
  try {
    for (const name of readdirSync(hooksDir)) {
      const file = join(hooksDir, name);
      const mode = statSync(file).mode;
      if ((mode & 0o111) === 0) chmodSync(file, mode | 0o111);
    }
  } catch (error) {
    warn(`设置 hooks 执行位失败:${error.message}`);
    ok = false;
  }
}

if (!ok && !ignoreErrors) process.exit(1);
