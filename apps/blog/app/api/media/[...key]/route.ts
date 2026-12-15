import { cookies } from 'next/headers';
import { NextResponse } from 'next/server';

import { BLOG_API_BASE } from '@/lib/blog/api';
import { BLOG_SESSION_COOKIE } from '@/lib/blog/auth';

export const dynamic = 'force-dynamic';

export async function GET(
  request: Request,
  context: { params: Promise<{ key: string[] }> },
) {
  const session = (await cookies()).get(BLOG_SESSION_COOKIE)?.value;
  if (!session) {
    return NextResponse.json(
      { code: 'blog.login_required', message: '请先登录' },
      { status: 401 },
    );
  }
  const { key } = await context.params;
  if (
    key.length === 0 ||
    key.some(
      (part) => !part || part === '.' || part === '..' || part.includes('\\'),
    )
  ) {
    return NextResponse.json(
      { code: 'blog.media_not_found', message: '图片不存在' },
      { status: 404 },
    );
  }
  const path = key.map((part) => encodeURIComponent(part)).join('/');
  let upstream: Response;
  try {
    upstream = await fetch(`${BLOG_API_BASE}/private/media/${path}`, {
      cache: 'no-store',
      headers: {
        accept: request.headers.get('accept') ?? '*/*',
        cookie: `bm_session=${session}`,
        ...(request.headers.get('if-none-match')
          ? { 'if-none-match': request.headers.get('if-none-match') as string }
          : {}),
      },
    });
  } catch {
    return NextResponse.json(
      { code: 'blog.auth_unreachable', message: '博客服务暂时不可用' },
      { status: 502 },
    );
  }
  if (!upstream.ok && upstream.status !== 304) {
    return new NextResponse(null, { status: upstream.status });
  }
  const headers = new Headers({
    'cache-control': 'private, no-store',
    'x-content-type-options': 'nosniff',
  });
  const contentType = upstream.headers.get('content-type');
  if (contentType) {
    headers.set('content-type', contentType);
  }
  return new NextResponse(upstream.status === 304 ? null : upstream.body, {
    status: upstream.status,
    headers,
  });
}
