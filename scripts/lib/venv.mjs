/**
 * 共享 venv 路径解析:POSIX 在 .venv/bin,Windows 在 .venv/Scripts。
 * 所有 Node 脚本统一从这里取路径,避免把 bin/ 写死导致 Windows 必挂。
 */
import { join } from 'node:path';

export function venvPython(root) {
  return process.platform === 'win32'
    ? join(root, '.venv', 'Scripts', 'python.exe')
    : join(root, '.venv', 'bin', 'python');
}

export function venvBin(root, name) {
  return process.platform === 'win32'
    ? join(root, '.venv', 'Scripts', `${name}.exe`)
    : join(root, '.venv', 'bin', name);
}
