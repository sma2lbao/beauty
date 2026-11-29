import { revalidateTag } from 'next/cache';
import { NextResponse } from 'next/server';

/**
 * blog-service 发布/下线文章后由 outbox dispatcher 回调:
 * POST {tags: ['blog-posts', 'blog-post:<slug>', ...]},头 x-revalidate-secret。
 * 只接受 blog-* 命名空间,避免被当成任意缓存失效入口。
 */
export const dynamic = 'force-dynamic';

const SECRET_HEADER = 'x-revalidate-secret';
const TAG_PATTERN =
  /^blog-(?:posts|taxonomy|series|archive|feed|sitemap|post:[a-z0-9][a-z0-9-]*)$/;
const MAX_TAGS = 50;

export async function POST(request: Request) {
  const secret = process.env.BLOG_REVALIDATE_SECRET;
  if (!secret) {
    return NextResponse.json(
      { error: 'revalidate.disabled' },
      { status: 503 },
    );
  }

  if (request.headers.get(SECRET_HEADER) !== secret) {
    return NextResponse.json(
      { error: 'revalidate.forbidden' },
      { status: 401 },
    );
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json(
      { error: 'revalidate.invalid_body' },
      { status: 400 },
    );
  }

  const rawTags =
    typeof body === 'object' && body !== null && 'tags' in body
      ? (body as { tags?: unknown }).tags
      : undefined;

  const tags = Array.isArray(rawTags)
    ? [
        ...new Set(
          rawTags.filter(
            (tag): tag is string =>
              typeof tag === 'string' && TAG_PATTERN.test(tag),
          ),
        ),
      ].slice(0, MAX_TAGS)
    : [];

  if (tags.length === 0) {
    return NextResponse.json(
      { error: 'revalidate.no_tags' },
      { status: 400 },
    );
  }

  for (const tag of tags) {
    revalidateTag(tag, 'max');
  }

  return NextResponse.json({ revalidated: true, tags });
}
