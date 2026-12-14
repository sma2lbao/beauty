'use client';

import { useEffect } from 'react';

import { initTheme, toggleTheme, useTheme } from '@/lib/theme';

/** 亮/暗主题切换按钮:图标表示点击后会进入的主题,偏好写入 localStorage。 */
export function ThemeToggle() {
  const theme = useTheme();
  const target = theme === 'dark' ? '浅色主题' : '深色主题';

  useEffect(() => {
    // 挂载时同步主题并监听系统 prefers-color-scheme(未保存偏好时跟随系统)
    initTheme();
  }, []);

  return (
    <button
      type="button"
      aria-label={`切换到${target}`}
      title={`切换到${target}`}
      onClick={toggleTheme}
      className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-ha-border text-ha-muted transition-colors hover:border-ha-border-strong hover:text-ha-text"
    >
      {theme === 'dark' ? (
        <svg
          aria-hidden="true"
          width="15"
          height="15"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <circle cx="12" cy="12" r="4" />
          <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41" />
        </svg>
      ) : (
        <svg
          aria-hidden="true"
          width="15"
          height="15"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />
        </svg>
      )}
    </button>
  );
}
