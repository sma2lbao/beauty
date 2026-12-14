import { fileURLToPath, URL } from 'node:url';

import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

import { thresholds } from '../../vitest.config.mts';

/**
 * W2 R-21:官网最小测试配置(此前零测试)。
 * 只测纯函数与可直 render 的客户端组件:
 * - sitemap/robots 是纯函数,直接 import 断言返回结构;
 * - layout 的 metadata 是导出对象,断言字段;
 * - landing-page.tsx 标了 'use client',可用 jsdom render,断言关键 CTA href。
 */
export default defineConfig({
  plugins: [react()],
  // Vitest 4 的 cacheDir 是 Vite 顶层配置,不属于 test 对象
  cacheDir: '../../node_modules/.vite/apps/site',
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('.', import.meta.url)),
    },
    // 与 Next 的 @beauty/source 条件一致：测试消费 design 源码而不是 dist
    conditions: ['@beauty/source'],
  },
  test: {
    name: '@beauty/site',
    root: import.meta.dirname,
    watch: false,
    globals: true,
    environment: 'jsdom',
    include: [
      'app/**/*.{test,spec}.{ts,tsx}',
      'components/**/*.{test,spec}.{ts,tsx}',
      'lib/**/*.{test,spec}.{ts,tsx}',
    ],
    reporters: ['default'],
    coverage: {
      reportsDirectory: './test-output/vitest/coverage',
      provider: 'v8' as const,
      thresholds: thresholds['@beauty/site'],
    },
  },
});
