import { NextResponse } from 'next/server';

import {
  BLOG_CSRF_COOKIE,
  BLOG_SESSION_COOKIE,
  BLOG_SESSION_MAX_AGE,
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

function cookieValue(headers: Headers, name: string): string | null {
  for (const header of headers.getSetCookie()) {
    const first = header.split(';', 1)[0] ?? '';
    if (first.startsWith(`${name}=`)) {
      const value = first.slice(name.length + 1);
      return value.startsWith('"') && value.endsWith('"')
        ? value.slice(1, -1)
        : value;
    }
  }
  return null;
}

export async function POST(request: Request) {
  if (!sameOrigin(request)) {
    return NextResponse.json(
      { code: 'blog.csrf_invalid', message: '请求来源无效' },
      { status: 403 },
    );
  }

  let body: { email?: unknown; password?: unknown };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json(
      { code: 'blog.login_invalid', message: '登录请求格式无效' },
      { status: 400 },
    );
  }
  if (typeof body.email !== 'string' || typeof body.password !== 'string') {
    return NextResponse.json(
      { code: 'blog.login_invalid', message: '请输入邮箱和密码' },
      { status: 400 },
    );
  }

  let upstream: Response;
  try {
    upstream = await fetch(`${gatewayBaseUrl()}/api/auth/login`, {
      method: 'POST',
      cache: 'no-store',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ email: body.email, password: body.password }),
    });
  } catch {
    return NextResponse.json(
      { code: 'blog.auth_unreachable', message: '登录服务暂时不可用' },
      { status: 502 },
    );
  }

  const payload = await upstream.json().catch(() => ({}));
  if (!upstream.ok) {
    return NextResponse.json(payload, { status: upstream.status });
  }

  const session = cookieValue(upstream.headers, 'bm_session');
  const csrf = cookieValue(upstream.headers, 'bm_csrf');
  if (!session) {
    return NextResponse.json(
      { code: 'blog.auth_invalid_response', message: '登录服务未返回会话' },
      { status: 502 },
    );
  }

  const response = NextResponse.json({
    authenticated: true,
    user: payload.user ?? null,
  });
  const secure = process.env.NODE_ENV === 'production';
  response.cookies.set(BLOG_SESSION_COOKIE, session, {
    httpOnly: true,
    secure,
    sameSite: 'lax',
    path: '/',
    maxAge: BLOG_SESSION_MAX_AGE,
  });
  if (csrf) {
    response.cookies.set(BLOG_CSRF_COOKIE, csrf, {
      httpOnly: true,
      secure,
      sameSite: 'lax',
      path: '/',
      maxAge: BLOG_SESSION_MAX_AGE,
    });
  }
  return response;
}
