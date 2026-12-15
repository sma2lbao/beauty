import type { NextConfig } from 'next';

/**
 * 博客是 SSR/ISR 应用:页面在请求时由 Next 服务端渲染,
 * 内容来自 api-gateway 的 /api/blog/*(blog-service)。
 * Vercel 独立项目:Root Directory = apps/blog,BLOG_API_BASE 指向网关。
 */
const nextConfig: NextConfig = {
  images: { unoptimized: true },
  trailingSlash: false,
  async headers() {
    const privateHeaders = [
      { key: 'Cache-Control', value: 'private, no-store' },
      { key: 'X-Robots-Tag', value: 'noindex, nofollow' },
    ];
    return [
      { source: '/private', headers: privateHeaders },
      { source: '/private/:path*', headers: privateHeaders },
      { source: '/login', headers: privateHeaders },
      { source: '/api/auth/:path*', headers: privateHeaders },
      { source: '/api/media/:path*', headers: privateHeaders },
    ];
  },
  // 直接消费 monorepo 内组件库的 TS 源码(@beauty/source 条件),需由 Next 转译
  transpilePackages: ['@beauty/design'],
};

export default nextConfig;
