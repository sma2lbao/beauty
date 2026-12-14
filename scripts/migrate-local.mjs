#!/usr/bin/env node
/**
 * 本地数据库迁移跨平台入口(scripts/migrate-local.py 的 Node 包装)。
 *
 * 复制缺失的 .env → 校验共享 venv → 用共享 venv 的 python 执行
 * scripts/migrate-local.py(实际迁移逻辑与 SQLite/Postgres 策略在那个 Python 脚本里)。
 * Windows 自动取 .venv/Scripts/python.exe,不再写死 .venv/bin/python。
 */
import { spawnSync } from 'node:child_process';
import { accessSync, constants, copyFileSync, existsSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { loadServices } from './lib/services.mjs';
import { venvPython } from './lib/venv.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
process.env.UV_CACHE_DIR ||= join(ROOT, '.uv-cache');
process.env.UV_PYTHON_INSTALL_DIR ||= join(ROOT, '.uv-python');

function isExecutable(path) {
  if (!existsSync(path)) return false;
  try {
    accessSync(path, constants.X_OK);
    return true;
  } catch {
    return process.platform === 'win32';
  }
}

// 缺 .env 时先由 .env.example 复制(与 dev.mjs 的 ensureEnv 一致),迁移才能读到库地址。
for (const service of loadServices()) {
  if (!service.alembic) continue;
  const envPath = join(ROOT, 'services', service.name, '.env');
  const examplePath = `${envPath}.example`;
  if (!existsSync(envPath) && existsSync(examplePath)) {
    copyFileSync(examplePath, envPath);
    console.log(`  已创建 services/${service.name}/.env`);
  }
}

const python = venvPython(ROOT);
if (!isExecutable(python)) {
  console.error(
    '❌ 缺少共享 venv(.venv):先跑一次 npm run dev(会自动 uv sync),',
  );
  console.error('   或手动执行 npx nx run agent-orchestrator:sync.');
  process.exit(1);
}

// aiosqlite 只在各服务的 dev group(SQLite 覆盖库/测试用);被剪掉时
// alembic 异步引擎在 SQLite 路径会 import 失败(默认 Postgres 路径用 asyncpg)。
const probe = spawnSync(python, ['-c', 'import aiosqlite'], {
  stdio: 'ignore',
  env: process.env,
  windowsHide: true,
});
if (probe.status !== 0) {
  console.error(
    '⚠️  共享 venv 缺少 aiosqlite,SQLite 覆盖库迁移会失败;先补齐全 workspace dev 依赖:',
  );
  console.error(
    '   npx nx run agent-orchestrator:sync --args="--all-packages --all-groups"',
  );
}

const result = spawnSync(python, [join(ROOT, 'scripts', 'migrate-local.py')], {
  cwd: ROOT,
  stdio: 'inherit',
  env: process.env,
  windowsHide: true,
});
if (result.error) {
  console.error(`❌ 无法执行共享 venv python:${result.error.message}`);
  process.exit(1);
}
process.exit(result.status ?? 1);
