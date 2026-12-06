/**
 * 界面纯函数格式化:时间、耗时、体积、错误文案。
 *
 * web 与 desktop 此前各有一份实现,已经漂移(12/24 小时制、负数体积);
 * 这里作为单一真源,语义取两者中更完整/更一致的一版:
 * - clockTime 固定 24 小时制(hour12: false);
 * - formatBytes 非有限值或 <= 0 一律显示 '0 B';
 * - formatDuration 非法值返回空串(调用方直接拼进元信息)。
 *
 * 不含 DOM/React 依赖,可在主进程、渲染进程与 Web 共用。
 */

/** 相对时间:刚刚 / 3 分钟前 / 2 小时前 / 昨天 / 10月13日。 */
export function relativeTime(value?: string | null): string {
  if (!value) return '';
  const timestamp = Date.parse(value);
  if (Number.isNaN(timestamp)) return '';
  const diff = Date.now() - timestamp;
  const abs = Math.abs(diff);
  const formatter = new Intl.RelativeTimeFormat('zh-CN', { numeric: 'auto' });
  if (abs < 60_000) return '刚刚';
  if (abs < 3_600_000)
    return formatter.format(-Math.round(diff / 60_000), 'minute');
  if (abs < 86_400_000) {
    return formatter.format(-Math.round(diff / 3_600_000), 'hour');
  }
  if (abs < 7 * 86_400_000) {
    return formatter.format(-Math.round(diff / 86_400_000), 'day');
  }
  return new Date(timestamp).toLocaleDateString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
  });
}

/** 时:分(24 小时制),用于消息与事件的时间戳。 */
export function clockTime(value?: string | null): string {
  if (!value) return '';
  const timestamp = Date.parse(value);
  if (Number.isNaN(timestamp)) return '';
  return new Date(timestamp).toLocaleTimeString('zh-CN', {
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}

/**
 * 毫秒 → 人类可读耗时(120ms / 1.2s / 1m05s)。
 *
 * 空值/非法值/负数返回空串,调用方直接拼进元信息。
 */
export function formatDuration(ms: number | null | undefined): string {
  if (typeof ms !== 'number' || !Number.isFinite(ms) || ms < 0) return '';
  if (ms < 1000) return `${Math.round(ms)}ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`;
  return `${Math.floor(ms / 60_000)}m${Math.round((ms % 60_000) / 1000)}s`;
}

/** 文件体积:B / KB / MB,保留一位小数;非有限值或 <= 0 显示 '0 B'。 */
export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/** 统一把未知错误转成可读中文文案。 */
export function errorMessage(error: unknown): string {
  if (error instanceof Error && error.message) return error.message;
  if (typeof error === 'string' && error.trim()) return error;
  return '发生未知错误,请重试';
}
