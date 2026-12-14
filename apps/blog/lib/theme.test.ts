import { afterEach, describe, expect, it, vi } from 'vitest';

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

function fakeDocument(initialDark = true) {
  const classes = new Set(initialDark ? ['dark'] : []);
  const meta = { content: '#08090A' };
  const root = {
    classList: {
      contains: (name: string) => classes.has(name),
      toggle: (name: string, force?: boolean) => {
        if (force === undefined) {
          if (classes.has(name)) classes.delete(name);
          else classes.add(name);
          return classes.has(name);
        }
        if (force) classes.add(name);
        else classes.delete(name);
        return force;
      },
    },
  };
  return {
    documentElement: root,
    querySelector: (selector: string) =>
      selector === 'meta[name="theme-color"]' ? meta : null,
    meta,
    classes,
  };
}

function fakeStorage(initial: Record<string, string> = {}) {
  const store = new Map(Object.entries(initial));
  return {
    store,
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => {
      store.set(key, value);
    },
  };
}

function fakeMedia(initialDark: boolean) {
  const listeners = new Set<() => void>();
  const media = {
    matches: initialDark,
    addEventListener: (_type: string, listener: () => void) =>
      listeners.add(listener),
    removeEventListener: (_type: string, listener: () => void) =>
      listeners.delete(listener),
  };
  return {
    media,
    setMatches(matches: boolean) {
      media.matches = matches;
      for (const listener of [...listeners]) listener();
    },
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('blog theme (SSR/node)', () => {
  it('无 document 时读取结果安全回退暗色', () => {
    expect(getTheme()).toBe('dark');
    expect(THEME_INIT_SCRIPT).toContain(THEME_STORAGE_KEY);
  });

  it('读写偏好并切换 html.dark', () => {
    const doc = fakeDocument(true);
    const storage = fakeStorage();
    vi.stubGlobal('document', doc);
    vi.stubGlobal('window', { localStorage: storage });

    expect(getStoredTheme()).toBe('dark');
    storage.setItem(THEME_STORAGE_KEY, 'light');
    expect(getStoredTheme()).toBe('light');
    initTheme();
    expect(doc.classes.has('dark')).toBe(false);
    expect(doc.meta.content).toBe('#FFFFFF');
    expect(getTheme()).toBe('light');

    toggleTheme();
    expect(doc.classes.has('dark')).toBe(true);
    expect(storage.getItem(THEME_STORAGE_KEY)).toBe('dark');
    applyTheme('light');
    expect(getTheme()).toBe('light');
    setTheme('dark');
    expect(getTheme()).toBe('dark');
  });

  it('无 meta 或存储抛错时仍能切换', () => {
    const doc = fakeDocument(true);
    doc.querySelector = () => null;
    const storage = {
      getItem: () => {
        throw new Error('denied');
      },
      setItem: () => {
        throw new Error('denied');
      },
    };
    vi.stubGlobal('document', doc);
    vi.stubGlobal('window', { localStorage: storage });

    expect(getStoredTheme()).toBe('dark');
    expect(() => setTheme('light')).not.toThrow();
    expect(doc.classes.has('dark')).toBe(false);
  });

  it('非法存储值回退暗色', () => {
    const doc = fakeDocument(true);
    const storage = fakeStorage({ [THEME_STORAGE_KEY]: 'weird' });
    vi.stubGlobal('document', doc);
    vi.stubGlobal('window', { localStorage: storage });
    expect(getStoredTheme()).toBe('dark');
  });

  it('未保存偏好时跟随系统主题并响应系统切换', () => {
    const doc = fakeDocument(true);
    const storage = fakeStorage();
    const { media, setMatches } = fakeMedia(false);
    vi.stubGlobal('document', doc);
    vi.stubGlobal('window', {
      localStorage: storage,
      matchMedia: () => media,
    });

    expect(getSystemTheme()).toBe('light');
    expect(getStoredTheme()).toBe('light');
    initTheme();
    expect(doc.classes.has('dark')).toBe(false);
    setMatches(true);
    expect(doc.classes.has('dark')).toBe(true);

    // 显式保存后不再被系统主题覆盖
    setTheme('light');
    setMatches(false);
    setMatches(true);
    expect(doc.classes.has('dark')).toBe(false);
  });

  it('已保存偏好优先于系统主题', () => {
    const doc = fakeDocument(true);
    const storage = fakeStorage({ [THEME_STORAGE_KEY]: 'dark' });
    const { media } = fakeMedia(false);
    vi.stubGlobal('document', doc);
    vi.stubGlobal('window', {
      localStorage: storage,
      matchMedia: () => media,
    });
    expect(getStoredTheme()).toBe('dark');
  });

  it('初始化脚本包含系统主题判断', () => {
    expect(THEME_INIT_SCRIPT).toContain('prefers-color-scheme: dark');
  });
});
