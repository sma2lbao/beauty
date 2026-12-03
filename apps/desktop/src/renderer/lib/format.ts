/**
 * 界面用的纯函数格式化工具:时间、体积、路径、错误文案。
 *
 * relativeTime / clockTime / formatBytes / errorMessage 已收敛到
 * `@beauty/app-utils`;这里保留桌面端特有的路径与二进制嗅探工具。
 */

export {
  clockTime,
  errorMessage,
  formatBytes,
  relativeTime,
} from '@beauty/app-utils';

/** 路径末段(兼容 POSIX 与 Windows 分隔符)。 */
export function baseName(path: string): string {
  const normalized = path.replace(/[\\/]+$/, '');
  const index = normalized.lastIndexOf('/');
  return index === -1 ? normalized : normalized.slice(index + 1);
}

/** 把绝对路径拆成面包屑片段,根段(盘符或首段)保留原样。 */
export function pathSegments(path: string): string[] {
  const normalized = path.replace(/\\/g, '/').replace(/\/+$/, '');
  if (!normalized) return [];
  const segments = normalized.split('/');
  return segments[0] === ''
    ? segments.slice(1).map((item) => `/${item}`)
    : segments;
}

/** 文本是否像二进制内容(用于预览时的可读提示)。 */
export function looksBinary(content: string): boolean {
  const sample = content.slice(0, 4096);
  for (let index = 0; index < sample.length; index += 1) {
    const code = sample.charCodeAt(index);
    if (code === 0) return true;
    if (code < 9 || (code > 13 && code < 32)) return true;
  }
  return false;
}
