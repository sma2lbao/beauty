import type { MetadataRoute } from 'next';

import { blogConfig } from '@/blog.config';

export const dynamic = 'force-static';

export default function robots(): MetadataRoute.Robots {
  return {
    rules: [
      {
        userAgent: '*',
        allow: '/',
        disallow: ['/private', '/login', '/api/'],
      },
    ],
    sitemap: `${blogConfig.siteUrl}/sitemap.xml`,
  };
}
