import { redirect } from 'next/navigation';

import { BLOG_API_BASE, type ApiPost, type ApiPostMeta } from './api';
import { requireBlogSession, safeNextPath } from './auth';
import {
  toPostMeta,
  toTopic,
  toTopicSummary,
  type Post,
  type PostMeta,
  type Topic,
  type TopicSummary,
} from './posts';

const PRIVATE_API_BASE = `${BLOG_API_BASE}/private`;
const SLUG_PATTERN = /^[a-z0-9][a-z0-9-]*$/;
const PAGE_SIZE = 100;

async function privateGet<T>(
  path: string,
  session: string,
  nextPath: string,
): Promise<T | null> {
  const response = await fetch(`${PRIVATE_API_BASE}${path}`, {
    cache: 'no-store',
    headers: {
      accept: 'application/json',
      cookie: `bm_session=${session}`,
    },
  });
  if (response.status === 401) {
    redirect(`/login?next=${encodeURIComponent(safeNextPath(nextPath))}`);
  }
  if (response.status === 404) {
    return null;
  }
  if (!response.ok) {
    throw new Error(`[blog] GET /private${path} 失败:HTTP ${response.status}`);
  }
  return (await response.json()) as T;
}

export async function getPrivatePosts(
  nextPath = '/private',
): Promise<PostMeta[]> {
  const session = await requireBlogSession(nextPath);
  const posts: PostMeta[] = [];
  for (let offset = 0; ; offset += PAGE_SIZE) {
    const page = await privateGet<ApiPostMeta[]>(
      `/posts?limit=${PAGE_SIZE}&offset=${offset}`,
      session,
      nextPath,
    );
    if (!page) {
      return posts;
    }
    posts.push(...page.map(toPostMeta));
    if (page.length < PAGE_SIZE) {
      return posts;
    }
  }
}

export async function getPrivateTopics(
  nextPath = '/private',
): Promise<TopicSummary[]> {
  const session = await requireBlogSession(nextPath);
  const raw = await privateGet<Parameters<typeof toTopicSummary>[0][]>(
    '/topics',
    session,
    nextPath,
  );
  return (raw ?? []).map(toTopicSummary);
}

export async function getPrivatePost(
  slug: string,
  nextPath: string,
): Promise<Post | null> {
  if (!SLUG_PATTERN.test(slug)) {
    return null;
  }
  const session = await requireBlogSession(nextPath);
  const raw = await privateGet<ApiPost>(
    `/posts/${encodeURIComponent(slug)}`,
    session,
    nextPath,
  );
  return raw ? { ...toPostMeta(raw), content: raw.content } : null;
}

export async function getPrivateTopic(
  slug: string,
  nextPath: string,
): Promise<Topic | null> {
  if (!SLUG_PATTERN.test(slug)) {
    return null;
  }
  const session = await requireBlogSession(nextPath);
  const raw = await privateGet<Parameters<typeof toTopic>[0]>(
    `/topics/${encodeURIComponent(slug)}`,
    session,
    nextPath,
  );
  return raw ? toTopic(raw) : null;
}
