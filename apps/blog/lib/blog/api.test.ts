import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  BlogApiError,
  blogGet,
  blogGetFeed,
  blogGetOptional,
  blogGetPreview,
} from './api';

const POLICY = { revalidate: 60, tags: ['blog-posts'] };

afterEach(() => {
  vi.unstubAllGlobals();
});

function stubFetch(handler: (url: URL, init?: RequestInit) => Response) {
  const mock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    return handler(new URL(String(input)), init);
  });
  vi.stubGlobal('fetch', mock);
  return mock;
}

describe('blogGet', () => {
  it('解析 JSON 并带上缓存策略', async () => {
    const mock = stubFetch(
      () =>
        new Response(JSON.stringify({ ok: true }), {
          headers: { 'content-type': 'application/json' },
        }),
    );

    await expect(blogGet('/tags', POLICY)).resolves.toEqual({ ok: true });

    const [url, init] = mock.mock.calls[0] ?? [];
    expect(String(url)).toBe('http://127.0.0.1:8007/api/blog/tags');
    expect(init).toMatchObject({
      cache: 'force-cache',
      headers: { accept: 'application/json' },
      next: { revalidate: 60, tags: ['blog-posts'] },
    });
  });

  it('非 2xx 抛 BlogApiError', async () => {
    stubFetch(() => new Response('boom', { status: 502 }));

    const error = (await blogGet('/posts', POLICY).catch(
      (cause: unknown) => cause,
    )) as BlogApiError;

    expect(error).toBeInstanceOf(BlogApiError);
    expect(error).toMatchObject({ path: '/posts', status: 502 });
    expect(error.message).toContain('HTTP 502');
  });
});

describe('blogGetOptional', () => {
  it('404 视为不存在', async () => {
    stubFetch(() => new Response('not found', { status: 404 }));

    await expect(blogGetOptional('/posts/missing', POLICY)).resolves.toBeNull();
  });

  it('其他错误照常抛出', async () => {
    stubFetch(() => new Response('boom', { status: 500 }));

    await expect(blogGetOptional('/posts/x', POLICY)).rejects.toBeInstanceOf(
      BlogApiError,
    );
  });
});

describe('blogGetPreview', () => {
  it('把 token 拼进查询串且不缓存', async () => {
    const mock = stubFetch(
      () =>
        new Response(JSON.stringify({ slug: 'draft' }), {
          headers: { 'content-type': 'application/json' },
        }),
    );

    await expect(
      blogGetPreview('/preview/posts/draft', '123.abc+déf'),
    ).resolves.toEqual({ slug: 'draft' });

    const [url, init] = mock.mock.calls[0] ?? [];
    expect(String(url)).toBe(
      `http://127.0.0.1:8007/api/blog/preview/posts/draft?token=${encodeURIComponent(
        '123.abc+déf',
      )}`,
    );
    expect(init?.cache).toBe('no-store');
    expect(init?.next).toBeUndefined();
  });

  it('签名错误时抛 BlogApiError', async () => {
    stubFetch(
      () =>
        new Response('{"code":"blog.preview_token_invalid"}', { status: 403 }),
    );

    await expect(
      blogGetPreview('/preview/posts/draft', 'bad'),
    ).rejects.toMatchObject({ status: 403 });
  });
});

describe('blogGetFeed', () => {
  it('按 RSS 拉取原文并缓存 1 小时', async () => {
    const mock = stubFetch(() => new Response('<rss/>', { status: 200 }));

    await expect(blogGetFeed()).resolves.toBe('<rss/>');

    const [, init] = mock.mock.calls[0] ?? [];
    expect(init?.headers).toEqual({ accept: 'application/rss+xml' });
    expect(init?.next).toEqual({
      revalidate: 3600,
      tags: ['blog-feed', 'blog-sitemap'],
    });
  });

  it('feed 拉取失败时抛错', async () => {
    stubFetch(() => new Response('boom', { status: 503 }));

    await expect(blogGetFeed()).rejects.toThrow(/feed\.xml/);
  });
});
