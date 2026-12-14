import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  THEME_INIT_SCRIPT,
  THEME_STORAGE_KEY,
  applyTheme,
  getStoredTheme,
  getSystemTheme,
  getTheme,
  initTheme,
  setTheme,
  toggleTheme,
} from './theme';

function stubMatchMedia(initialDark: boolean) {
  const listeners = new Set<() => void>();
  const media = {
    matches: initialDark,
    media: '(prefers-color-scheme: dark)',
    addEventListener: (_type: string, listener: () => void) =>
      listeners.add(listener),
    removeEventListener: (_type: string, listener: () => void) =>
      listeners.delete(listener),
  } as unknown as MediaQueryList;
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    writable: true,
    value: () => media,
  });
  return {
    media,
    setMatches(matches: boolean) {
      (media as unknown as { matches: boolean }).matches = matches;
      for (const listener of [...listeners]) listener();
    },
  };
}

beforeEach(() => {
  localStorage.clear();
  document.documentElement.className = 'dark';
  document.head.innerHTML = '<meta name="theme-color" content="#08090A" />';
});

afterEach(() => {
  Reflect.deleteProperty(window, 'matchMedia');
  vi.unstubAllGlobals();
});

describe('theme', () => {
  it('默认暗色,非法存储值回退暗色', () => {
    expect(getStoredTheme()).toBe('dark');
    localStorage.setItem(THEME_STORAGE_KEY, 'weird');
    expect(getStoredTheme()).toBe('dark');
    localStorage.setItem(THEME_STORAGE_KEY, 'light');
    expect(getStoredTheme()).toBe('light');
  });

  it('未保存偏好时跟随系统主题并响应系统切换', () => {
    const { setMatches } = stubMatchMedia(false);
    expect(getSystemTheme()).toBe('light');
    expect(getStoredTheme()).toBe('light');

    initTheme();
    expect(document.documentElement.classList.contains('dark')).toBe(false);
    setMatches(true);
    expect(document.documentElement.classList.contains('dark')).toBe(true);

    // 显式保存后不再被系统主题覆盖
    setTheme('light');
    setMatches(false);
    setMatches(true);
    expect(document.documentElement.classList.contains('dark')).toBe(false);
  });

  it('已保存偏好优先于系统主题', () => {
    stubMatchMedia(false);
    localStorage.setItem(THEME_STORAGE_KEY, 'dark');
    expect(getStoredTheme()).toBe('dark');
  });

  it('重复 initTheme 复用监听并在媒体对象变化时重新绑定', () => {
    stubMatchMedia(false);
    initTheme();
    initTheme();
    const { setMatches } = stubMatchMedia(true);
    initTheme();
    setMatches(false);
    expect(document.documentElement.classList.contains('dark')).toBe(false);
    expect(getTheme()).toBe('light');
  });

  it('无 document 时 getTheme 回退暗色', () => {
    vi.stubGlobal('document', undefined);
    expect(getTheme()).toBe('dark');
  });

  it('applyTheme 切换 dark class 与 theme-color', () => {
    applyTheme('light');
    expect(document.documentElement.classList.contains('dark')).toBe(false);
    expect(
      document
        .querySelector('meta[name="theme-color"]')
        ?.getAttribute('content'),
    ).toBe('#FFFFFF');
    expect(getTheme()).toBe('light');

    applyTheme('dark');
    expect(document.documentElement.classList.contains('dark')).toBe(true);
    expect(
      document
        .querySelector('meta[name="theme-color"]')
        ?.getAttribute('content'),
    ).toBe('#08090A');
  });

  it('没有 theme-color meta 时也能切换主题', () => {
    document.head.innerHTML = '';
    expect(() => applyTheme('light')).not.toThrow();
  });

  it('setTheme/toggleTheme/initTheme 协同工作', () => {
    initTheme();
    expect(document.documentElement.classList.contains('dark')).toBe(true);
    setTheme('light');
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe('light');
    expect(document.documentElement.classList.contains('dark')).toBe(false);
    toggleTheme();
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe('dark');
    expect(document.documentElement.classList.contains('dark')).toBe(true);
  });

  it('存储不可用时仍能读取/切换当前页面主题', () => {
    const spy = vi
      .spyOn(Storage.prototype, 'getItem')
      .mockImplementation(() => {
        throw new Error('denied');
      });
    expect(getStoredTheme()).toBe('dark');
    spy.mockRestore();

    const setSpy = vi
      .spyOn(Storage.prototype, 'setItem')
      .mockImplementation(() => {
        throw new Error('denied');
      });
    expect(() => setTheme('light')).not.toThrow();
    expect(document.documentElement.classList.contains('dark')).toBe(false);
    setSpy.mockRestore();
  });

  it('初始化脚本包含共享存储 key 与系统主题判断', () => {
    expect(THEME_INIT_SCRIPT).toContain(THEME_STORAGE_KEY);
    expect(THEME_INIT_SCRIPT).toContain('prefers-color-scheme: dark');
  });
});
