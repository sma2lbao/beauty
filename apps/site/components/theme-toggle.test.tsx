import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';

import { THEME_STORAGE_KEY } from '@/lib/theme';

import { ThemeToggle } from './theme-toggle';

beforeEach(() => {
  localStorage.clear();
  document.documentElement.className = 'dark';
});

describe('ThemeToggle', () => {
  it('点击切换主题并更新可访问名', () => {
    render(<ThemeToggle />);
    fireEvent.click(screen.getByRole('button', { name: '切换到浅色主题' }));
    expect(document.documentElement.classList.contains('dark')).toBe(false);
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe('light');
    expect(
      screen.queryByRole('button', { name: '切换到深色主题' }),
    ).not.toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '切换到深色主题' }));
    expect(document.documentElement.classList.contains('dark')).toBe(true);
  });
});
