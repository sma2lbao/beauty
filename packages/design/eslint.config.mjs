import { react } from '@beauty/eslint-config';

/**
 * design 组件库的变体常量(alertVariants/buttonVariants/…)是公开 API,
 * 供业务侧组合使用;它们不是组件,react-refresh 的「只导出组件」约束
 * 不适用于这四个文件。其余组件仍按默认规则检查。
 */
const VARIANT_FILES = [
  'src/components/alert/alert.tsx',
  'src/components/button/button.tsx',
  'src/components/dropdown-menu/dropdown-menu.tsx',
  'src/components/tag/tag.tsx',
];

export default [
  ...react(),
  {
    files: VARIANT_FILES,
    rules: { 'react-refresh/only-export-components': 'off' },
  },
];
