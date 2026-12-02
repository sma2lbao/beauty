import type { AnchorHTMLAttributes, ReactNode } from 'react';

/**
 * 官网里的通用链接:
 * - `/landing` 映射到官网首页 `/`;
 * - 控制台路径(/login、/runs、/changes…)映射到 app 域名;
 * - 其余(/about、/docs…)留在官网内部;
 * - #锚点原样保留。
 */
export const APP_URL =
  process.env.NEXT_PUBLIC_APP_URL ??
  (process.env.NODE_ENV === 'production'
    ? 'https://app.beautymoon.cn'
    : 'http://localhost:5173');

/** 源码仓库:页头图标入口,新窗口打开。 */
export const GITHUB_URL = 'https://github.com/sma2lbao/beauty';

/**
 * 周边站点:独立子域 + 独立 Vercel 项目,官网只做外链、不做反代
 * (见 docs/contracts/blog.md:博客用子域,不占官网 /blog)。
 */
export const ECOSYSTEM_LINKS = [
  {
    href: 'https://blog.beautymoon.cn',
    label: '学习博客',
    domain: 'blog.beautymoon.cn',
  },
  {
    href: 'https://design.beautymoon.cn',
    label: '组件文档',
    domain: 'design.beautymoon.cn',
  },
] as const;

const APP_PATH_PREFIXES = [
  '/login',
  '/runs',
  '/changes',
  '/knowledge',
  '/settings',
  '/workspace',
  '/outbox',
  '/dashboard',
];

export function appUrl(path: string): string {
  return APP_URL.replace(/\/$/, '') + path;
}

export function Link({
  to,
  children,
  ...rest
}: {
  to: string;
  children: ReactNode;
} & Omit<AnchorHTMLAttributes<HTMLAnchorElement>, 'href'>) {
  const href =
    to === '/landing'
      ? '/'
      : to.startsWith('#')
        ? to
        : APP_PATH_PREFIXES.some(
              (prefix) => to === prefix || to.startsWith(prefix + '/'),
            )
          ? appUrl(to)
          : to;
  return (
    <a href={href} {...rest}>
      {children}
    </a>
  );
}
