import { NextRequest, NextResponse } from 'next/server';

import {
  BLOG_CSRF_COOKIE,
  BLOG_SESSION_COOKIE,
  gatewayBaseUrl,
} from '@/lib/blog/auth';

function sameOrigin(request: Request): boolean {
  const origin = request.headers.get('origin');
  if (!origin) {
    return true;
  }
  try {
    const expected =
      request.headers.get('x-forwarded-host') ??
      request.headers.get('host') ??
      new URL(request.url).host;
    return new URL(origin).host === expected;
  } catch {
    return false;
  }
}

export async function POST(request: NextRequest) {
  if (!sameOrigin(request)) {
    return NextResponse.json(
      { code: 'blog.csrf_invalid', message: '请求来源无效' },
      { status: 403 },
    );
  }
  const session = request.cookies.get(BLOG_SESSION_COOKIE)?.value;
  const csrf = request.cookies.get(BLOG_CSRF_COOKIE)?.value;
  if (session && csrf) {
    try {
      await fetch(`${gatewayBaseUrl()}/api/auth/logout`, {
        method: 'POST',
        cache: 'no-store',
        headers: {
          cookie: `bm_session=${session}; bm_csrf=${csrf}`,
          'x-csrf-token': csrf,
        },
      });
    } catch {
      // 上游暂时不可达时仍清除浏览器会话,避免本地继续处于登录状态。
    }
  }
  const response = new NextResponse(null, { status: 204 });
  response.cookies.set(BLOG_SESSION_COOKIE, '', { path: '/', maxAge: 0 });
  response.cookies.set(BLOG_CSRF_COOKIE, '', { path: '/', maxAge: 0 });
  return response;
}
