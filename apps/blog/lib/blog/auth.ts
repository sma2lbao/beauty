import { cookies } from 'next/headers';
import { redirect } from 'next/navigation';

import { BLOG_API_BASE } from './api';

export const BLOG_SESSION_COOKIE = 'blog_session';
export const BLOG_CSRF_COOKIE = 'blog_csrf';
export const BLOG_SESSION_MAX_AGE = 7 * 24 * 3600;

/** 博客 BFF 到网关的根地址;BLOG_API_BASE 默认是 .../api/blog。 */
export function gatewayBaseUrl(): string {
  const configured = process.env.BLOG_GATEWAY_BASE?.trim();
  if (configured) {
    return configured.replace(/\/+$/, '');
  }
  return BLOG_API_BASE.replace(/\/api\/blog$/, '').replace(/\/+$/, '');
}

/** 只允许站内相对路径作为登录后的回跳地址。 */
export function safeNextPath(
  raw: string | null | undefined,
  fallback = '/private',
): string {
  if (!raw || !raw.startsWith('/') || raw.startsWith('//')) {
    return fallback;
  }
  if (raw.includes('\\') || raw.includes('\r') || raw.includes('\n')) {
    return fallback;
  }
  return raw;
}

export async function getBlogSessionValue(): Promise<string | null> {
  const store = await cookies();
  return store.get(BLOG_SESSION_COOKIE)?.value ?? null;
}

export async function requireBlogSession(nextPath: string): Promise<string> {
  const value = await getBlogSessionValue();
  if (!value) {
    redirect(`/login?next=${encodeURIComponent(safeNextPath(nextPath))}`);
  }
  return value;
}

export function gatewaySessionHeaders(
  session: string,
  csrf?: string | null,
): Record<string, string> {
  const parts = [`bm_session=${session}`];
  if (csrf) {
    parts.push(`bm_csrf=${csrf}`);
  }
  return { cookie: parts.join('; ') };
}
