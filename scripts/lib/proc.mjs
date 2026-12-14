/**
 * 跨平台端口探测与进程树清理(dev.mjs / reset-local.mjs 共用)。
 *
 * - 端口探测走 Node net,不依赖 lsof / /dev/tcp / nc;
 * - pid 查询:POSIX 用 lsof,Windows 解析 netstat -ano;
 * - 进程树清理:POSIX 杀进程组(负 pid),Windows 用 taskkill /T;
 * - 归属判定沿用「cwd/可执行文件在仓库内才回收」,避免误杀别的项目。
 */
import { execFileSync, spawnSync } from 'node:child_process';
import http from 'node:http';
import net from 'node:net';

export function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function probeTcp(host, port, timeoutMs) {
  return new Promise((resolve) => {
    const socket = net.connect({ host, port });
    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      socket.destroy();
      resolve(value);
    };
    socket.setTimeout(timeoutMs);
    socket.once('connect', () => finish(true));
    socket.once('timeout', () => finish(false));
    socket.once('error', () => finish(false));
  });
}

/** 端口是否被监听(IPv4 回环优先,再试 IPv6 回环,覆盖 Vite 的 localhost 绑定)。 */
export async function isPortOpen(port, timeoutMs = 400) {
  if (await probeTcp('127.0.0.1', port, timeoutMs)) return true;
  return probeTcp('::1', port, timeoutMs);
}

function checkHttp(url, timeoutMs) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      resolve(value);
    };
    const req = http.get(url, { timeout: timeoutMs }, (res) => {
      res.resume();
      finish(res.statusCode >= 200 && res.statusCode < 400);
    });
    req.on('timeout', () => {
      req.destroy();
      finish(false);
    });
    req.on('error', () => finish(false));
  });
}

/** HTTP 健康检查:2s 超时,任一候选 URL 返回 2xx/3xx 即视为健康。 */
export async function httpHealthy(urls, timeoutMs = 2000) {
  for (const url of Array.isArray(urls) ? urls : [urls]) {
    if (await checkHttp(url, timeoutMs)) return true;
  }
  return false;
}

function execText(command, args) {
  try {
    return execFileSync(command, args, {
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore'],
      windowsHide: true,
    });
  } catch {
    return '';
  }
}

function parseNetstatPid(output, port) {
  for (const line of output.split(/\r?\n/)) {
    const cols = line.trim().split(/\s+/);
    if (cols.length < 5 || cols[0].toUpperCase() !== 'TCP') continue;
    const local = cols[1] ?? '';
    if (!local.endsWith(`:${port}`)) continue;
    const foreign = cols[2] ?? '';
    const state = cols[3] ?? '';
    const isListen = foreign.endsWith(':0') || /LISTEN/i.test(state);
    if (!isListen) continue;
    const pid = Number(cols[cols.length - 1]);
    if (Number.isInteger(pid) && pid > 0) return String(pid);
  }
  return null;
}

/** 监听指定端口的进程 pid;拿不到返回 null(不抛错)。 */
export function listeningPid(port) {
  if (process.platform === 'win32') {
    for (const proto of ['tcp', 'tcpv6']) {
      const pid = parseNetstatPid(
        execText('netstat', ['-ano', '-p', proto]),
        port,
      );
      if (pid) return pid;
    }
    return null;
  }
  const output = execText('lsof', [
    '-nP',
    `-iTCP:${port}`,
    '-sTCP:LISTEN',
    '-t',
  ]);
  const pid = output.trim().split(/\s+/).filter(Boolean)[0];
  return pid || null;
}

function normalizeWinPath(value) {
  return value.replace(/\//g, '\\').toLowerCase();
}

/** 进程是否属于本仓库(cwd/可执行文件/命令行落在仓库内)。 */
export function isRepoProcess(pid, root) {
  if (!pid) return false;
  if (process.platform === 'win32') {
    const script =
      `$p = Get-CimInstance Win32_Process -Filter "ProcessId=${Number(pid)}"; ` +
      'if ($p) { "$($p.ExecutablePath)|$($p.CommandLine)" }';
    const output = execText('powershell.exe', [
      '-NoProfile',
      '-NonInteractive',
      '-Command',
      script,
    ]).trim();
    if (!output) return false;
    const rootNorm = normalizeWinPath(root);
    return normalizeWinPath(output).includes(rootNorm);
  }
  const firstPath = (output) => {
    const line = output.split('\n').find((item) => item.startsWith('n'));
    return line ? line.slice(1) : '';
  };
  const inRoot = (value) => value === root || value.startsWith(root + '/');
  const cwd = firstPath(
    execText('lsof', ['-nP', '-p', String(pid), '-a', '-d', 'cwd', '-Fn']),
  );
  if (inRoot(cwd)) return true;
  const exe = firstPath(
    execText('lsof', ['-nP', '-p', String(pid), '-a', '-d', 'txt', '-Fn']),
  );
  return inRoot(exe);
}

export function isAlive(pid) {
  try {
    process.kill(Number(pid), 0);
    return true;
  } catch (error) {
    return error.code === 'EPERM';
  }
}

/** 终止进程树:force=false 先温和终止,Windows 用 taskkill /T 连带子进程。 */
export function killTree(pid, { force = false } = {}) {
  if (!pid) return;
  if (process.platform === 'win32') {
    const args = ['/PID', String(pid), '/T'];
    if (force) args.push('/F');
    spawnSync('taskkill', args, { stdio: 'ignore', windowsHide: true });
    return;
  }
  const signal = force ? 'SIGKILL' : 'SIGTERM';
  try {
    process.kill(-Number(pid), signal);
  } catch {
    // 非进程组组长(或已退出):退回单进程 kill
  }
  try {
    process.kill(Number(pid), signal);
  } catch {
    // 已退出
  }
}

export async function terminateTree(pid, { waitMs = 1500 } = {}) {
  if (!pid) return;
  killTree(pid, { force: false });
  const deadline = Date.now() + waitMs;
  while (Date.now() < deadline && isAlive(pid)) await sleep(100);
  if (isAlive(pid)) killTree(pid, { force: true });
}

/** 回收端口上的本仓库遗留实例;不是本仓库进程或拿不到 pid 时不动作。 */
export async function reclaimPort(port, root) {
  const pid = listeningPid(port);
  if (!pid || !isRepoProcess(pid, root)) return null;
  await terminateTree(pid);
  return pid;
}

export async function waitPortClosed(port, timeoutMs = 3000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (!(await isPortOpen(port))) return true;
    await sleep(150);
  }
  return false;
}
