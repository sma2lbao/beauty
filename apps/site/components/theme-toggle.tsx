'use client';

import { Moon, Sun } from 'lucide-react';
import { useEffect } from 'react';

import { initTheme, toggleTheme, useTheme } from '@/lib/theme';

/** 亮/暗主题切换按钮:描边图标按钮,与页头 GitHub 入口同一套控件语言。 */
export function ThemeToggle({ className = '' }: { className?: string }) {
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
      className={`inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-ha-border-strong text-ha-text-2 transition-colors hover:border-ha-ghost hover:bg-ha-panel hover:text-ha-text ${className}`.trim()}
    >
      {theme === 'dark' ? (
        <Sun aria-hidden="true" size={18} />
      ) : (
        <Moon aria-hidden="true" size={18} />
      )}
    </button>
  );
}
