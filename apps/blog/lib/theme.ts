/**
 * 主题偏好(亮/暗):与 @beauty/design 的 `.dark` 约定一致。
 *
 * - 未保存偏好时跟随系统 `prefers-color-scheme`(并监听系统切换);
 * - 用户显式切换后写入 localStorage(`beauty-theme`),此后不再被系统主题覆盖;
 * - layout 里的内联初始化脚本在首帧前套用偏好,避免闪一下暗色再切亮色;
 * - 状态以 <html> 的 `dark` class 为唯一真源,多个切换按钮共享同一份订阅。
 */
import { useSyncExternalStore } from 'react';

import { THEME_STORAGE_KEY } from './theme-init';
import type { Theme } from './theme-init';

export { THEME_INIT_SCRIPT, THEME_STORAGE_KEY } from './theme-init';
export type { Theme } from './theme-init';

const listeners = new Set<() => void>();
let attachedMedia: MediaQueryList | null = null;

function isTheme(value: string | null): value is Theme {
  return value === 'light' || value === 'dark';
}

/** 仅读取用户显式保存的偏好;没有合法值时返回 null。 */
function getStoredPreference(): Theme | null {
  try {
    const stored = window.localStorage.getItem(THEME_STORAGE_KEY);
    return isTheme(stored) ? stored : null;
  } catch {
    return null;
  }
}

/** 系统主题;无 matchMedia(SSR/测试环境)时回退暗色。 */
export function getSystemTheme(): Theme {
  if (
    typeof window === 'undefined' ||
    typeof window.matchMedia !== 'function'
  ) {
    return 'dark';
  }
  return window.matchMedia('(prefers-color-scheme: dark)').matches
    ? 'dark'
    : 'light';
}

/** 初始主题:已保存偏好优先,否则跟随系统。 */
export function getStoredTheme(): Theme {
  return getStoredPreference() ?? getSystemTheme();
}

export function applyTheme(theme: Theme): void {
  const root = document.documentElement;
  root.classList.toggle('dark', theme === 'dark');
  const meta = document.querySelector<HTMLMetaElement>(
    'meta[name="theme-color"]',
  );
  if (meta) {
    meta.content = theme === 'dark' ? '#08090A' : '#FFFFFF';
  }
}

function handleSystemChange(): void {
  if (getStoredPreference() !== null) return;
  applyTheme(getSystemTheme());
  for (const listener of listeners) listener();
}

export function initTheme(): void {
  applyTheme(getStoredTheme());
  if (
    typeof window === 'undefined' ||
    typeof window.matchMedia !== 'function'
  ) {
    return;
  }
  const media = window.matchMedia('(prefers-color-scheme: dark)');
  if (attachedMedia === media) return;
  attachedMedia?.removeEventListener('change', handleSystemChange);
  media.addEventListener('change', handleSystemChange);
  attachedMedia = media;
}

export function getTheme(): Theme {
  if (typeof document === 'undefined') return 'dark';
  return document.documentElement.classList.contains('dark') ? 'dark' : 'light';
}

export function setTheme(theme: Theme): void {
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // localStorage 不可用时仍切换当前页面的主题
  }
  applyTheme(theme);
  for (const listener of listeners) listener();
}

export function toggleTheme(): void {
  setTheme(getTheme() === 'dark' ? 'light' : 'dark');
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function useTheme(): Theme {
  return useSyncExternalStore(subscribe, getTheme, () => 'dark');
}
