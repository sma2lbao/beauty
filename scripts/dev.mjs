#!/usr/bin/env node
/**
 * 本地开发一键启动(默认连本机 compose Postgres,无需云依赖):
 *   - 九个业务服务 + API 网关 + Vite SPA
 *   - 缺 .env 时自动从 .env.example 复制
 *   - 启动前把本地数据库(默认 Postgres)迁移到 alembic head(create_all 不给已有表加列)
 *   - 统一日志与 Ctrl+C 清理
 *
 * 跨平台:Windows(PowerShell/CMD)与 macOS/Linux 共用;端口探测/进程树清理
 * 不依赖 bash/lsof(POSIX 见 scripts/lib/proc.mjs 的 lsof 分支)。
 *
 * 用法:
 *   node scripts/dev.mjs              # 启动后端 + API 网关 + web
 *   node scripts/dev.mjs --site       # 额外启动 Next.js 官网(:3000)
 *   node scripts/dev.mjs --no-web     # 只启动 Python 服务
 *   node scripts/dev.mjs --status     # 只检查健康状态
 *   node scripts/dev.mjs --force      # 启动前回收本仓库遗留的旧服务进程
 */
import { spawn, spawnSync } from 'node:child_process';
import {
  closeSync,
  copyFileSync,
  existsSync,
  mkdirSync,
  openSync,
  readFileSync,
  statSync,
} from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  httpHealthy,
  isAlive,
  isPortOpen,
  isRepoProcess,
  killTree,
  listeningPid,
  reclaimPort,
  sleep,
  terminateTree,
  waitPortClosed,
} from './lib/proc.mjs';
import { loadServices } from './lib/services.mjs';
import { venvPython } from './lib/venv.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const LOG_DIR = join(ROOT, '.cache', 'dev');
const NX_BIN = join(ROOT, 'node_modules', 'nx', 'dist', 'bin', 'nx.js');
mkdirSync(LOG_DIR, { recursive: true });

const services = loadServices();

let mode = 'start';
let withWeb = true;
let withSite = false;
let force = false;

function printHelp() {
  console.log(`本地开发一键启动(默认连本机 compose Postgres,无需云依赖):
  node scripts/dev.mjs              # 启动后端 + API 网关 + web
  node scripts/dev.mjs --site       # 额外启动 Next.js 官网(:3000)
  node scripts/dev.mjs --no-web     # 只启动 Python 服务
  node scripts/dev.mjs --status     # 只检查健康状态
  node scripts/dev.mjs --force      # 启动前回收本仓库遗留的旧服务进程`);
}

for (const arg of process.argv.slice(2)) {
  switch (arg) {
    case '--status':
      mode = 'status';
      break;
    case '--no-web':
      withWeb = false;
      break;
    case '--site':
      withSite = true;
      break;
    case '--force':
    case '--restart':
      force = true;
      break;
    case '-h':
    case '--help':
      printHelp();
      process.exit(0);
      break;
    default:
      console.error(`未知参数: ${arg}`);
      process.exit(2);
  }
}

// 受限环境(如 agent sandbox)下把 uv 缓存放仓库内;普通环境不覆盖已有配置
process.env.UV_CACHE_DIR ||= join(ROOT, '.uv-cache');
process.env.UV_PYTHON_INSTALL_DIR ||= join(ROOT, '.uv-python');

// 让回环地址绕过系统代理:服务间调用全走 127.0.0.1,而 httpx 的 trust_env
// 会继承系统代理,本机开着代理时健康检查/服务间请求会被转发并返回 502。
const currentNoProxy = process.env.NO_PROXY ?? '';
if (!`,${currentNoProxy},`.includes(',127.0.0.1,')) {
  process.env.NO_PROXY = currentNoProxy
    ? `127.0.0.1,localhost,::1,${currentNoProxy}`
    : '127.0.0.1,localhost,::1';
}
process.env.no_proxy = process.env.NO_PROXY;

function serviceHealthy(port, healthPath) {
  return httpHealthy(`http://127.0.0.1:${port}${healthPath}`);
}

function webHealthy() {
  return httpHealthy(['http://localhost:5173/', 'http://127.0.0.1:5173/']);
}

function siteHealthy() {
  return httpHealthy(['http://localhost:3000/', 'http://127.0.0.1:3000/']);
}

function ensureEnv(serviceName) {
  const envPath = join(ROOT, 'services', serviceName, '.env');
  const examplePath = `${envPath}.example`;
  if (!existsSync(envPath) && existsSync(examplePath)) {
    copyFileSync(examplePath, envPath);
    console.log(`  已创建 services/${serviceName}/.env`);
  }
}

function tailFile(logPath, lines = 30) {
  try {
    const content = readFileSync(logPath, 'utf8').trimEnd();
    if (!content) return '';
    return content.split(/\r?\n/).slice(-lines).join('\n');
  } catch {
    return '';
  }
}

if (mode === 'status') {
  let failed = false;
  for (const service of services) {
    if (await serviceHealthy(service.port, service.health)) {
      console.log(`✅ ${service.name}  http://127.0.0.1:${service.port}`);
    } else {
      console.log(`❌ ${service.name}  未就绪(:${service.port})`);
      failed = true;
    }
  }
  if (await webHealthy()) {
    console.log('✅ web    http://localhost:5173');
  } else {
    console.log('❌ web    未就绪(:5173)');
    failed = true;
  }
  if (await siteHealthy()) {
    console.log('✅ site   http://localhost:3000');
  } else {
    console.log('ℹ️  site   未启动(可选)');
  }
  process.exit(failed ? 1 : 0);
}

// managed: 本次脚本拉起的进程;startedPorts: 用于退出时兜底清理的端口
const managed = [];
const startedPorts = [];
let cleaning = false;
let stoppingSignal = false;

function startManaged({ name, port, nxArgs, logPath }) {
  const logFd = openSync(logPath, 'w');
  // 直接用当前 node 跑 nx CLI,不经过 shell/npx.cmd:Windows 下避免 cmd 引号与 PATH 差异,
  // POSIX 下也不需要再套一层 sh(进程组组长就是 nx 进程本身)。
  const child = spawn(process.execPath, [NX_BIN, ...nxArgs], {
    cwd: ROOT,
    env: process.env,
    detached: process.platform !== 'win32',
    windowsHide: true,
    stdio: ['ignore', logFd, logFd],
  });
  closeSync(logFd);
  const entry = { name, port, nxArgs, logPath, child };
  managed.push(entry);
  startedPorts.push(port);
  return entry;
}

async function cleanup() {
  if (cleaning) return;
  cleaning = true;
  if (managed.length === 0) return;
  console.log('');
  console.log('停止本地开发进程...');
  for (const entry of managed) {
    killTree(entry.child.pid, { force: false });
  }
  await sleep(1000);
  for (const entry of managed) {
    if (isAlive(entry.child.pid)) killTree(entry.child.pid, { force: true });
  }
  // 兜底:只清理本脚本记录过的端口上的本仓库残留(listener 的 cwd/命令行在仓库内)。
  for (const port of startedPorts) {
    if (!(await isPortOpen(port))) continue;
    const pid = listeningPid(port);
    if (pid && isRepoProcess(pid, ROOT)) {
      await terminateTree(pid);
      console.log(`  已清理 :${port} 残留进程(pid ${pid})`);
    }
  }
}

function flushStream(stream) {
  return new Promise((resolve) => {
    if (stream.destroyed || !stream.writable) {
      resolve();
      return;
    }
    stream.write('', () => resolve());
  });
}

async function flushStreams() {
  await Promise.all([flushStream(process.stdout), flushStream(process.stderr)]);
}

async function stopBySignal(exitCode) {
  if (stoppingSignal) return;
  stoppingSignal = true;
  await cleanup();
  await flushStreams();
  process.exit(exitCode);
}

process.on('SIGINT', () => {
  void stopBySignal(130);
});
process.on('SIGTERM', () => {
  void stopBySignal(143);
});
if (process.platform === 'win32') {
  process.on('SIGBREAK', () => {
    void stopBySignal(130);
  });
}

function ensureSharedVenv() {
  const python = venvPython(ROOT);
  let needsSync = !existsSync(join(ROOT, '.venv')) || !existsSync(python);
  if (!needsSync) {
    try {
      const lockTime = statSync(join(ROOT, 'uv.lock')).mtimeMs;
      const venvTime = statSync(join(ROOT, '.venv')).mtimeMs;
      if (lockTime > venvTime) needsSync = true;
    } catch {
      needsSync = true;
    }
  }
  if (!needsSync) {
    const probe = spawnSync(
      python,
      ['-c', 'import aiosqlite, asyncpg, socksio'],
      {
        stdio: 'ignore',
        env: process.env,
        windowsHide: true,
      },
    );
    if (probe.status !== 0) needsSync = true;
  }
  if (!needsSync) return;
  console.log('▶ 同步共享 venv(全 workspace dev 依赖)…');
  const result = spawnSync(
    process.execPath,
    [
      NX_BIN,
      'run',
      'agent-orchestrator:sync',
      '--args=--all-packages --all-groups',
    ],
    {
      cwd: ROOT,
      stdio: 'inherit',
      env: process.env,
      windowsHide: true,
    },
  );
  if (result.status !== 0) {
    console.error('⚠️  uv sync 失败,继续尝试启动(若服务报缺依赖,先手动执行:');
    console.error(
      '   npx nx run agent-orchestrator:sync --args="--all-packages --all-groups")',
    );
  }
}

function migrateLocal() {
  const result = spawnSync(
    process.execPath,
    [join(ROOT, 'scripts', 'migrate-local.mjs')],
    {
      cwd: ROOT,
      stdio: 'inherit',
      env: process.env,
    },
  );
  if (result.status !== 0) {
    console.error('❌ 本地数据库迁移失败,已中止启动;');
    console.error(
      '   先确认 Postgres 已启动:docker compose -f deploy/docker-compose.yml up -d postgres',
    );
    console.error(
      '   修复后重试,或 npm run dev:reset(会重置本地 Postgres 库与 SQLite/产物)。',
    );
    process.exit(1);
  }
}

async function waitForReady(name, portLabel, check, logPath, child) {
  for (let i = 0; i < 120; i += 1) {
    if (await check()) return true;
    if (child && (child.exitCode !== null || child.signalCode !== null)) {
      console.error(`❌ ${name} 进程已退出(${portLabel});日志:`);
      const tail = tailFile(logPath);
      if (tail) console.error(tail);
      return false;
    }
    await sleep(1000);
  }
  console.error(`❌ ${name} 启动超时(${portLabel});日志:`);
  const tail = tailFile(logPath);
  if (tail) console.error(tail);
  return false;
}

// 启动前把共享 venv 同步到「全 workspace dev 依赖」:
// nx sync target 底层是根目录 uv sync(只装根项目 dev group,会剪掉各服务 dev 依赖);
// 显式带 --all-packages --all-groups;检测到 aiosqlite/asyncpg/socksio 缺失时也会重新同步。
ensureSharedVenv();

// 启动服务前把本地数据库(默认 Postgres)迁移到 alembic head:
// 服务内 AUTO_CREATE_TABLES 的 create_all 只建缺失的表、不会给已有表加列。
migrateLocal();

// --force:先回收上次遗留的服务进程(只认 cwd/可执行文件落在本仓库内的进程)。
if (force) {
  const ports = [...services.map((service) => service.port), 5173];
  if (withSite) ports.push(3000);
  for (const port of ports) {
    const pid = await reclaimPort(port, ROOT);
    if (pid) {
      console.log(`  已回收 :${port} 上的旧实例(pid ${pid})`);
      await waitPortClosed(port);
    }
  }
}

for (const service of services) {
  ensureEnv(service.name);
  if (await isPortOpen(service.port)) {
    const pid = listeningPid(service.port);
    const detail = pid ? `(pid ${pid})` : '';
    console.log(
      `⚠️  ${service.name} 端口 :${service.port} 已被外部进程${detail}占用,跳过(不属于本次启动,不会清理;若是本仓库旧实例,用 --force 回收)`,
    );
    continue;
  }
  console.log(`▶ 启动 ${service.name}(:${service.port})`);
  startManaged({
    name: service.name,
    port: service.port,
    nxArgs: ['run', `${service.name}:serve`],
    logPath: join(LOG_DIR, `${service.name}.log`),
  });
}

if (withWeb) {
  if (await isPortOpen(5173)) {
    console.log('⚠️  web 已在 :5173 运行,跳过');
  } else {
    console.log('▶ 启动 web(:5173)');
    startManaged({
      name: 'web',
      port: 5173,
      nxArgs: ['dev', '@beauty/web'],
      logPath: join(LOG_DIR, 'web.log'),
    });
  }
}

if (withSite) {
  if (await isPortOpen(3000)) {
    console.log('⚠️  site 已在 :3000 运行,跳过');
  } else {
    console.log('▶ 启动 site(:3000)');
    startManaged({
      name: 'site',
      port: 3000,
      nxArgs: ['run', '@beauty/site:dev'],
      logPath: join(LOG_DIR, 'site.log'),
    });
  }
}

console.log('等待服务就绪(首次启动可能要先 uv sync)…');
let failed = false;
const byPort = new Map(managed.map((entry) => [entry.port, entry]));
for (const service of services) {
  const entry = byPort.get(service.port);
  const ok = await waitForReady(
    service.name,
    `:${service.port}`,
    () => serviceHealthy(service.port, service.health),
    join(LOG_DIR, `${service.name}.log`),
    entry?.child,
  );
  if (ok) {
    console.log(`✅ ${service.name} :${service.port}`);
  } else {
    failed = true;
  }
}

if (withWeb) {
  const entry = byPort.get(5173);
  const ok = await waitForReady(
    'web',
    ':5173',
    webHealthy,
    join(LOG_DIR, 'web.log'),
    entry?.child,
  );
  if (ok) {
    console.log('✅ web http://localhost:5173');
  } else {
    failed = true;
  }
}

if (withSite) {
  const entry = byPort.get(3000);
  const ok = await waitForReady(
    'site',
    ':3000',
    siteHealthy,
    join(LOG_DIR, 'site.log'),
    entry?.child,
  );
  if (ok) {
    console.log('✅ site http://localhost:3000');
  } else {
    failed = true;
  }
}

if (failed) {
  console.error(`有服务未就绪,请查看 ${LOG_DIR}/*.log`);
  await cleanup();
  await flushStreams();
  process.exit(1);
}

console.log('');
console.log('本地开发已就绪:');
if (withWeb) console.log('  Web      http://localhost:5173');
if (withSite) console.log('  官网     http://localhost:3000');
console.log('  API 网关  http://127.0.0.1:8007/api/health');
console.log(`  日志     ${LOG_DIR}`);
console.log('  Ctrl+C 停止本脚本启动的进程');
console.log('');

// 任一子进程退出即整体退出
while (true) {
  if (managed.length > 0) {
    for (const entry of managed) {
      if (entry.child.exitCode !== null || entry.child.signalCode !== null) {
        console.error(`⚠️  子进程 ${entry.child.pid} 已退出,停止其余进程`);
        await cleanup();
        await flushStreams();
        process.exit(1);
      }
    }
  }
  await sleep(2000);
}
