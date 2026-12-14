#!/usr/bin/env node
/**
 * 跨平台执行包装:补齐仓库内 uv 缓存默认值(外部已设置时尊重不覆盖),
 * 再执行给定命令。Nx project.json 的 run-commands 与根 npm 脚本共用它,
 * 不再写 POSIX 的 `export ... &&`(Windows cmd/PowerShell 不认)。
 *
 * 用法:
 *   node scripts/run-with-uv-env.mjs uv run uvicorn ...   # Python 项目 target
 *   node scripts/run-with-uv-env.mjs nx run-many -t lint  # 根脚本
 */
import { spawn } from 'node:child_process';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
process.env.UV_CACHE_DIR ||= join(root, '.uv-cache');
process.env.UV_PYTHON_INSTALL_DIR ||= join(root, '.uv-python');

const [command, ...args] = process.argv.slice(2);
if (!command) {
  console.error('usage: run-with-uv-env.mjs <command> [...args]');
  process.exit(2);
}

const isWin = process.platform === 'win32';

function quoteWinArg(value) {
  if (value === '') return '""';
  if (!/[\s"&|<>^()%!]/.test(value)) return value;
  return (
    '"' + value.replace(/(\\*)"/g, '$1$1\\"').replace(/(\\+)$/, '$1$1') + '"'
  );
}

const child = isWin
  ? spawn([command, ...args].map(quoteWinArg).join(' '), {
      stdio: 'inherit',
      env: process.env,
      cwd: process.cwd(),
      shell: true,
      windowsHide: true,
    })
  : spawn(command, args, {
      stdio: 'inherit',
      env: process.env,
      cwd: process.cwd(),
    });

child.on('error', (error) => {
  console.error(`无法执行 ${command}: ${error.message}`);
  process.exit(1);
});

for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => {
    if (!child.killed) child.kill(signal);
  });
}

child.on('exit', (code, signal) => {
  if (code !== null) process.exit(code);
  process.exit(signal ? 1 : 0);
});
