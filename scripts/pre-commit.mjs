#!/usr/bin/env node
/**
 * pre-commit:只格式化本次暂存的文件,避免把巨型 diff 带进提交。
 * lint / typecheck / test 等耗时检查留给 CI 与 npm run check。
 */

import { execFileSync, spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { resolve } from 'node:path';

import { venvBin } from './lib/venv.mjs';

const root = execFileSync('git', ['rev-parse', '--show-toplevel'], {
  encoding: 'utf8',
}).trim();
process.chdir(root);

const staged = execFileSync(
  'git',
  ['diff', '--cached', '--name-only', '--diff-filter=ACMR', '-z'],
  { encoding: 'utf8' },
)
  .split('\0')
  .filter(Boolean);

const prettierFiles = staged.filter((file) =>
  /\.(js|jsx|ts|tsx|mjs|cjs|json|md|mdx|css|yml|yaml)$/u.test(file),
);
const pythonFiles = staged.filter((file) => file.endsWith('.py'));

function run(command, args) {
  const result = spawnSync(command, args, {
    stdio: 'inherit',
    env: process.env,
  });
  if (result.error) {
    console.error(`无法执行 ${command}: ${result.error.message}`);
    process.exit(1);
  }
  if (result.status !== 0) process.exit(result.status ?? 1);
}

if (prettierFiles.length > 0) {
  // 直接跑 node 入口,避免 Windows 上 npx 是 npx.cmd 的 shell 差异。
  const prettierBin = resolve(root, 'node_modules/prettier/bin/prettier.cjs');
  run(process.execPath, [prettierBin, '--write', '--', ...prettierFiles]);
}

if (pythonFiles.length > 0) {
  process.env.UV_CACHE_DIR ??= resolve(root, '.uv-cache');
  process.env.UV_PYTHON_INSTALL_DIR ??= resolve(root, '.uv-python');
  // 优先用已同步的共享 venv,避免每次提交都触发 uv sync 剪裁依赖。
  const ruffBin = venvBin(root, 'ruff');
  const ruff = existsSync(ruffBin) ? [ruffBin] : ['uv', 'run', 'ruff'];
  run(ruff[0], [...ruff.slice(1), 'format', '--', ...pythonFiles]);
  run(ruff[0], [...ruff.slice(1), 'check', '--fix', '--', ...pythonFiles]);
}

const formatted = [...prettierFiles, ...pythonFiles];
if (formatted.length > 0) {
  run('git', ['add', '--', ...formatted]);
}
