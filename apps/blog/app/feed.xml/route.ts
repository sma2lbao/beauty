import { blogGetFeed } from '@/lib/blog/api';

/** 由 blog-service 生成 RSS,这里只做同源转发并沿用 fetch 缓存。 */
export const dynamic = 'force-dynamic';

export async function GET() {
  const xml = await blogGetFeed();

  return new Response(xml, {
    headers: {
      'content-type': 'application/rss+xml; charset=utf-8',
      'cache-control':
        'public, max-age=0, s-maxage=3600, stale-while-revalidate=86400',
    },
  });
}
