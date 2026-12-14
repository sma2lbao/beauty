import { Moon, Sun } from 'lucide-react';
import { useEffect } from 'react';

import { consoleButtonClass } from '@/components/console/button-class';
import { initTheme, toggleTheme, useTheme } from '@/lib/theme';
import { cn } from '@/lib/utils';

/** 亮/暗主题切换按钮:图标表示点击后会进入的主题,偏好写入 localStorage。 */
export function ThemeToggle({ className }: { className?: string }) {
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
      className={cn(
        consoleButtonClass({ variant: 'secondary', size: 'md' }),
        'h-[30px] w-[30px] shrink-0 px-0',
        className,
      )}
    >
      {theme === 'dark' ? (
        <Sun aria-hidden="true" className="h-3.5 w-3.5" />
      ) : (
        <Moon aria-hidden="true" className="h-3.5 w-3.5" />
      )}
    </button>
  );
}
