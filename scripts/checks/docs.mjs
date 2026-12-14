#!/usr/bin/env node
/**
 * docs.mjs —— 文档门禁统一入口（原 check-docs.sh 的编排层）。
 *
 * 顺序:
 *   1) prettier --check docs/**\/*.md
 *   2) docs-links.cjs：相对链接与锚点
 *   3) docs-drift.cjs：文档与代码事实漂移 + 手写文档禁止 file:line
 *   4) gen-docs.py --check：docs/reference 生成物新鲜度（无 .venv 时 SKIP）
 *
 * 检查逻辑留在这两个 .cjs 模块里（纯 Node、零新依赖），本文件只做编排与退出码，
 * 不再需要 bash 层，也不会出现三份 Markdown 遍历实现各自漂移。
 */
import { existsSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

import { venvPython } from '../lib/venv.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '..', '..');
process.chdir(root);

let failures = 0;
let total = 0;

function run(label, command, args, options = {}) {
  total += 1;
  console.log('== [docs] ' + label + ' ==');
  const result = spawnSync(command, args, {
    stdio: 'inherit',
    env: { ...process.env, ...(options.env ?? {}) },
    // Windows 上 npx 是 npx.cmd,需要经 cmd 解析;其它命令(process.execPath / venv python)直接执行。
    shell: process.platform === 'win32' && command === 'npx',
  });
  if (result.status === 0) {
    console.log('[PASS] ' + label);
  } else {
    console.log('[FAIL] ' + label);
    failures += 1;
  }
}

run('prettier 格式检查', 'npx', ['prettier', '--check', 'docs/**/*.md'], {
  env: { npm_config_cache: join(root, '.npm-cache') },
});
run('相对链接与锚点检查', process.execPath, [join(here, 'docs-links.cjs')]);
run('文档漂移检查', process.execPath, [join(here, 'docs-drift.cjs')]);

const python = venvPython(root);
if (existsSync(python)) {
  run('生成物新鲜度检查', python, [
    join(root, 'scripts', 'gen-docs.py'),
    '--check',
  ]);
} else {
  console.log(
    '== [docs] 生成物新鲜度检查 ==\n[SKIP] gen-docs（无 .venv；CI 由 e2e job 执行 python scripts/gen-docs.py --check）',
  );
}

console.log('== docs 汇总: ' + failures + ' 失败 ==');
process.exit(failures === 0 ? 0 : 1);
