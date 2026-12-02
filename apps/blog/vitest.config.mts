import { fileURLToPath, URL } from 'node:url';

import { defineConfig } from 'vitest/config';

import { thresholds } from '../../vitest.config.mts';

/**
 * 博客只测内容层(纯 Node,不渲染 React):
 * frontmatter 校验、排序/过滤、标签/系列/归档聚合、TOC 提取。
 */
export default defineConfig({
  // Vitest 4 的 cacheDir 是 Vite 顶层配置,不属于 test 对象
  cacheDir: '../../node_modules/.vite/apps/blog',
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('.', import.meta.url)),
    },
    conditions: ['@beauty/source'],
  },
  test: {
    name: '@beauty/blog',
    root: import.meta.dirname,
    watch: false,
    globals: true,
    environment: 'node',
    include: ['lib/**/*.{test,spec}.{ts,tsx}'],
    reporters: ['default'],
    coverage: {
      reportsDirectory: './test-output/vitest/coverage',
      provider: 'v8' as const,
      thresholds: thresholds['@beauty/blog'],
    },
  },
});
