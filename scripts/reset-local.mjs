#!/usr/bin/env node
/**
 * 清空本地开发数据(Postgres 各服务库 + SQLite 覆盖库 + 本地产物),保留 .env 与源码。
 * 用法:
 *   node scripts/reset-local.mjs          # 交互确认
 *   node scripts/reset-local.mjs --yes    # 不确认
 *   node scripts/reset-local.mjs --force  # 服务仍在运行也强制删除(不推荐)
 */
import { spawnSync } from 'node:child_process';
import { existsSync, readdirSync, rmSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { createInterface } from 'node:readline/promises';
import { fileURLToPath } from 'node:url';

import { isPortOpen } from './lib/proc.mjs';
import { loadServices } from './lib/services.mjs';
import { venvPython } from './lib/venv.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const services = loadServices();

let yes = false;
let force = false;
for (const arg of process.argv.slice(2)) {
  switch (arg) {
    case '--yes':
    case '-y':
      yes = true;
      break;
    case '--force':
      force = true;
      break;
    case '-h':
    case '--help':
      console.log(`清空本地开发数据(Postgres 各服务库 + SQLite 覆盖库 + 本地产物),保留 .env 与源码。
用法:
  node scripts/reset-local.mjs          # 交互确认
  node scripts/reset-local.mjs --yes    # 不确认
  node scripts/reset-local.mjs --force  # 服务仍在运行也强制删除(不推荐)`);
      process.exit(0);
      break;
    default:
      console.error(`未知参数: ${arg}`);
      process.exit(2);
  }
}

const pgDatabases = services
  .filter((service) => service.database)
  .map((service) => service.database);

// 收集 services 下 maxdepth 2 的 SQLite 库与 .artifacts/.cache 目录。
function collectServiceFiles(dir, depth, state) {
  let entries;
  try {
    entries = readdirSync(dir, { withFileTypes: true });
  } catch {
    return;
  }
  for (const entry of entries) {
    const nextDepth = depth + 1;
    if (nextDepth > 2) continue;
    const full = join(dir, entry.name);
    if (entry.isFile() && entry.name.endsWith('.db')) {
      state.dbFiles.push(full);
    } else if (entry.isDirectory()) {
      if (entry.name === '.artifacts' || entry.name === '.cache') {
        state.cacheDirs.push(full);
      }
      if (nextDepth < 2) {
        collectServiceFiles(full, nextDepth, state);
      }
    }
  }
}

const collected = { dbFiles: [], cacheDirs: [] };
collectServiceFiles(join(ROOT, 'services'), 0, collected);

function display(path) {
  return relative(ROOT, path).split('\\').join('/');
}

// 服务运行时删库可能导致状态错乱;端口探测走 Node net,不依赖 lsof。
let running = false;
for (const service of services) {
  if (await isPortOpen(service.port)) {
    running = true;
    break;
  }
}
if (running && !force) {
  console.error('检测到服务仍在运行(端口 8001–8010)。');
  console.error('请先 Ctrl+C 停止 npm run dev,或加 --force 强制删除。');
  process.exit(1);
}

console.log('将重置以下本地数据:');
console.log(`  Postgres 库(本机 compose,drop 后重建):${pgDatabases.join(' ')}`);
for (const file of collected.dbFiles) console.log(`  ${display(file)}`);
for (const dir of collected.cacheDirs) console.log(`  ${display(dir)}`);
console.log('  .cache/dev');

if (!yes) {
  const rl = createInterface({
    input: process.stdin,
    output: process.stdout,
  });
  const answer = await rl.question('确认继续?[y/N] ');
  rl.close();
  if (!/^(y|yes)$/i.test(answer.trim())) {
    console.log('已取消');
    process.exit(0);
  }
}

function resetPostgres() {
  const python = venvPython(ROOT);
  if (!existsSync(python)) {
    console.log(
      'ℹ️  缺少共享 venv(.venv),跳过 Postgres 重置(先跑一次 npm run dev)。',
    );
    return;
  }
  const result = spawnSync(
    python,
    [join(ROOT, 'scripts', 'reset-local-db.py')],
    {
      cwd: ROOT,
      stdio: 'inherit',
      env: process.env,
      windowsHide: true,
    },
  );
  if (result.error) {
    console.error(`❌ 无法执行共享 venv python:${result.error.message}`);
    process.exit(1);
  }
  if (result.status !== 0) process.exit(result.status ?? 1);
}

resetPostgres();

for (const file of collected.dbFiles) rmSync(file, { force: true });
for (const dir of collected.cacheDirs) {
  rmSync(dir, { recursive: true, force: true });
}
rmSync(join(ROOT, '.cache', 'dev'), { recursive: true, force: true });

console.log(
  '已重置。重新执行 npm run dev 启动;启动前会自动迁移到 alembic head。',
);
