import { fileURLToPath, URL } from 'node:url';

import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

import { thresholds } from '../../vitest.config.mts';

export default defineConfig({
  plugins: [react()],
  // Vitest 4 的 cacheDir 是 Vite 顶层配置,不属于 test 对象
  cacheDir: '../../node_modules/.vite/apps/web',
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
    // 与 vite.config.ts 一致：workspace 包直接消费源码，避免测试打到 design 的 dist
    conditions: ['@beauty/source'],
  },
  test: {
    name: '@beauty/web',
    root: import.meta.dirname,
    watch: false,
    globals: true,
    environment: 'jsdom',
    setupFiles: ['./src/vitest.setup.ts'],
    include: ['src/**/*.{test,spec}.{js,mjs,cjs,ts,mts,cts,jsx,tsx}'],
    reporters: ['default'],
    coverage: {
      reportsDirectory: './test-output/vitest/coverage',
      provider: 'v8' as const,
      thresholds: thresholds['@beauty/web'],
    },
  },
});
