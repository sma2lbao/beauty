import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  estimateReadingMinutes,
  flattenTopicChapters,
  getAdjacentPosts,
  getAllPosts,
  getAllSeries,
  getAllTags,
  getAllTopics,
  getArchive,
  getPostBySlug,
  getPostForPreview,
  getPostsByTag,
  getTopic,
} from './posts';
import { extractToc } from './toc';

interface RawFrontmatter {
  title: string;
  description: string;
  date: string;
  updated?: string | null;
  tags: string[];
  series?: string | null;
  seriesOrder?: number | null;
  topic?: string | null;
  topicTitle?: string | null;
  topicOrder?: number | null;
  topicPart?: string | null;
  sourceUrl?: string | null;
  draft: boolean;
  lang: 'ts' | 'python' | 'mixed';
  demo?: Record<string, unknown> | null;
}

function rawFrontmatter(
  overrides: Partial<RawFrontmatter> = {},
): RawFrontmatter {
  return {
    title: '标题',
    description: '摘要',
    date: '2026-01-01',
    tags: ['typescript'],
    draft: false,
    lang: 'ts',
    ...overrides,
  };
}

function rawPost(slug: string, overrides: Partial<RawFrontmatter> = {}) {
  return {
    slug,
    frontmatter: rawFrontmatter(overrides),
    readingMinutes: 2,
  };
}

interface Call {
  url: URL;
  init?: RequestInit;
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

function stubFetch(
  handler: (url: URL) => Response | Promise<Response>,
): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input));
      calls.push({ url, init });
      return handler(url);
    }),
  );
  return calls;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('getAllPosts', () => {
  it('请求 /posts 并按接口返回顺序映射 frontmatter', async () => {
    const calls = stubFetch(() =>
      json([
        rawPost('newer', {
          date: '2026-02-01',
          series: null,
          seriesOrder: null,
        }),
        rawPost('older', { date: '2026-01-01', updated: null, demo: null }),
      ]),
    );

    const posts = await getAllPosts();

    expect(posts.map((post) => post.slug)).toEqual(['newer', 'older']);
    expect(posts[0]?.frontmatter.series).toBeUndefined();
    expect(posts[1]?.frontmatter.updated).toBeUndefined();
    expect(posts[1]?.readingMinutes).toBe(2);
    expect(calls[0]?.url.pathname).toBe('/api/blog/posts');
    expect(calls[0]?.url.searchParams.get('limit')).toBe('100');
    expect(calls[0]?.url.searchParams.get('offset')).toBe('0');
    expect(calls[0]?.init?.cache).toBe('force-cache');
    expect(calls[0]?.init?.next).toEqual({
      revalidate: 60,
      tags: ['blog-posts'],
    });
  });

  it('丢弃 demo 中显式为 null 的可选字段', async () => {
    stubFetch(() =>
      json([
        rawPost('demo-post', {
          demo: {
            repo: 'beauty',
            commit: null,
            live: null,
            status: 'runnable',
          },
        }),
      ]),
    );

    const posts = await getAllPosts();

    expect(posts[0]?.frontmatter.demo).toEqual({
      repo: 'beauty',
      status: 'runnable',
    });
  });

  it('满 100 篇时继续翻页直到取完', async () => {
    const calls = stubFetch((url) => {
      const offset = Number(url.searchParams.get('offset') ?? '0');
      if (offset === 0) {
        return json(
          Array.from({ length: 100 }, (_, index) =>
            rawPost(`post-${String(index).padStart(3, '0')}`),
          ),
        );
      }
      return json([rawPost('last')]);
    });

    const posts = await getAllPosts();

    expect(posts).toHaveLength(101);
    expect(posts.at(-1)?.slug).toBe('last');
    expect(calls.map((call) => call.url.searchParams.get('offset'))).toEqual([
      '0',
      '100',
    ]);
  });

  it('服务端 frontmatter 不合法时抛错', async () => {
    stubFetch(() => json([rawPost('bad', { title: '' })]));

    await expect(getAllPosts()).rejects.toThrow(
      /服务端返回的 frontmatter 无效/,
    );
  });

  it('接口 5xx 时抛 BlogApiError', async () => {
    stubFetch(() => json({ code: 'boom' }, 500));

    await expect(getAllPosts()).rejects.toThrow(/GET \/posts\?limit=100/);
  });
});

describe('getPostBySlug', () => {
  it('返回正文与阅读时长', async () => {
    const calls = stubFetch(() =>
      json({ ...rawPost('hello'), content: '## 小节\n\n正文' }),
    );

    const post = await getPostBySlug('hello');

    expect(post?.content).toContain('## 小节');
    expect(post?.frontmatter.title).toBe('标题');
    expect(calls[0]?.url.pathname).toBe('/api/blog/posts/hello');
    expect(calls[0]?.init?.next).toEqual({
      revalidate: 60,
      tags: ['blog-post:hello', 'blog-posts'],
    });
  });

  it('404 返回 null', async () => {
    stubFetch(() => json({ code: 'blog.post_not_found' }, 404));

    await expect(getPostBySlug('missing')).resolves.toBeNull();
  });

  it('拒绝路径穿越且不发请求', async () => {
    const calls = stubFetch(() => json(rawPost('x')));

    await expect(getPostBySlug('../package')).resolves.toBeNull();
    expect(calls).toHaveLength(0);
  });
});

describe('getPostForPreview', () => {
  it('走预览接口并映射正文', async () => {
    const calls = stubFetch(() =>
      json({
        ...rawPost('draft-post', { draft: true }),
        content: '## 草稿小节',
      }),
    );

    const post = await getPostForPreview('draft-post', '123.abc');

    expect(post?.content).toBe('## 草稿小节');
    expect(post?.frontmatter.draft).toBe(true);
    expect(calls[0]?.url.pathname).toBe('/api/blog/preview/posts/draft-post');
    expect(calls[0]?.url.searchParams.get('token')).toBe('123.abc');
    expect(calls[0]?.init?.cache).toBe('no-store');
  });

  it('403/404 与非法 slug 返回 null', async () => {
    stubFetch(() => json({ code: 'blog.preview_token_invalid' }, 403));
    await expect(getPostForPreview('draft', 'bad')).resolves.toBeNull();

    stubFetch(() => json({ code: 'blog.post_not_found' }, 404));
    await expect(getPostForPreview('missing', 'token')).resolves.toBeNull();

    const calls = stubFetch(() => json(rawPost('x')));
    await expect(getPostForPreview('../package', 'token')).resolves.toBeNull();
    await expect(getPostForPreview('hello', '')).resolves.toBeNull();
    expect(calls).toHaveLength(0);
  });
});

describe('getAdjacentPosts', () => {
  it('透传 newer/older', async () => {
    stubFetch(() => json({ newer: rawPost('newer'), older: rawPost('older') }));

    const adjacent = await getAdjacentPosts('current');

    expect(adjacent.newer?.slug).toBe('newer');
    expect(adjacent.older?.slug).toBe('older');
  });

  it('首尾与未知 slug 返回 null', async () => {
    stubFetch(() => json({ newer: null, older: null }));

    expect(await getAdjacentPosts('only')).toEqual({
      newer: null,
      older: null,
    });
    expect(await getAdjacentPosts('../bad')).toEqual({
      newer: null,
      older: null,
    });
  });

  it('相邻接口 404 时退化为空邻居', async () => {
    stubFetch(() => json({ code: 'blog.post_not_found' }, 404));

    expect(await getAdjacentPosts('missing')).toEqual({
      newer: null,
      older: null,
    });
  });
});

describe('聚合', () => {
  it('标签直接使用服务端计数', async () => {
    const calls = stubFetch(() =>
      json([
        { tag: 'typescript', count: 3 },
        { tag: 'labs', count: 1 },
      ]),
    );

    await expect(getAllTags()).resolves.toEqual([
      { tag: 'typescript', count: 3 },
      { tag: 'labs', count: 1 },
    ]);
    expect(calls[0]?.url.pathname).toBe('/api/blog/tags');
    expect(calls[0]?.init?.next).toEqual({
      revalidate: 300,
      tags: [
        'blog-posts',
        'blog-taxonomy',
        'blog-series',
        'blog-topics',
        'blog-archive',
      ],
    });
  });

  it('按标签取文章并对标签做 URL 编码', async () => {
    const calls = stubFetch(() => json([rawPost('python-asyncio-notes')]));

    const posts = await getPostsByTag('C++ 笔记');

    expect(posts.map((post) => post.slug)).toEqual(['python-asyncio-notes']);
    expect(calls[0]?.url.pathname).toBe(
      `/api/blog/tags/${encodeURIComponent('C++ 笔记')}/posts`,
    );
  });

  it('系列与归档保持服务端顺序', async () => {
    const calls = stubFetch((url) => {
      if (url.pathname === '/api/blog/series') {
        return json([
          {
            name: 'HTTP 基础',
            posts: [rawPost('http-caching'), rawPost('http-cookie')],
            latestDate: '2026-03-01',
          },
        ]);
      }
      return json([{ year: '2026', posts: [rawPost('http-caching')] }]);
    });

    const series = await getAllSeries();
    const archive = await getArchive();

    expect(series[0]?.name).toBe('HTTP 基础');
    expect(series[0]?.posts.map((post) => post.slug)).toEqual([
      'http-caching',
      'http-cookie',
    ]);
    expect(series[0]?.latestDate).toBe('2026-03-01');
    expect(archive[0]?.year).toBe('2026');
    expect(calls).toHaveLength(2);
  });
});

describe('专题', () => {
  const topicSummary = {
    slug: 'fastapi',
    title: 'FastAPI 精读',
    subtitle: null,
    description: '逐章精读 FastAPI 官方文档。',
    status: 'ongoing',
    kind: 'translation',
    lang: 'python',
    coverUrl: null,
    postCount: 2,
    latestDate: '2026-12-02',
    source: {
      title: 'FastAPI Documentation',
      url: 'https://fastapi.tiangolo.com/',
      author: 'Sebastián Ramírez',
      license: 'MIT',
      licenseUrl: 'https://github.com/fastapi/fastapi/blob/master/LICENSE',
      repo: 'https://github.com/fastapi/fastapi',
    },
  };

  it('getAllTopics 走 /topics 并归一化来源', async () => {
    const calls = stubFetch(() => json([topicSummary]));

    const topics = await getAllTopics();

    expect(topics[0]?.slug).toBe('fastapi');
    expect(topics[0]?.subtitle).toBeNull();
    expect(topics[0]?.source?.licenseUrl).toContain('LICENSE');
    expect(calls[0]?.url.pathname).toBe('/api/blog/topics');
    expect(calls[0]?.init?.next).toEqual({
      revalidate: 300,
      tags: [
        'blog-posts',
        'blog-taxonomy',
        'blog-series',
        'blog-topics',
        'blog-archive',
      ],
    });
  });

  it('getTopic 映射分部章节并可拍平', async () => {
    const calls = stubFetch(() =>
      json({
        ...topicSummary,
        intro: '## 导读',
        parts: [
          {
            name: '教程',
            posts: [
              rawPost('chapter-1', {
                topic: 'fastapi',
                topicTitle: 'FastAPI 精读',
                topicOrder: 1,
                topicPart: '教程',
              }),
            ],
          },
          {
            name: null,
            posts: [rawPost('chapter-2', { topic: 'fastapi', topicOrder: 2 })],
          },
        ],
      }),
    );

    const topic = await getTopic('fastapi');

    expect(topic?.intro).toBe('## 导读');
    expect(topic?.parts.map((part) => part.name)).toEqual(['教程', null]);
    const chapters = topic ? flattenTopicChapters(topic) : [];
    expect(chapters.map((post) => post.slug)).toEqual([
      'chapter-1',
      'chapter-2',
    ]);
    expect(topic?.parts[0]?.posts[0]?.frontmatter.topicOrder).toBe(1);
    expect(calls[0]?.url.pathname).toBe('/api/blog/topics/fastapi');
    expect(calls[0]?.init?.next).toEqual({
      revalidate: 60,
      tags: ['blog-topics', 'blog-posts', 'blog-topic:fastapi'],
    });
  });

  it('getTopic 对 404 与非法 slug 返回 null', async () => {
    const calls = stubFetch(() => json({ code: 'blog.topic_not_found' }, 404));
    await expect(getTopic('missing')).resolves.toBeNull();

    const blocked = stubFetch(() => json(topicSummary));
    await expect(getTopic('../admin')).resolves.toBeNull();
    expect(calls).toHaveLength(1);
    expect(blocked).toHaveLength(0);
  });

  it('文章 frontmatter 透传专题字段', async () => {
    stubFetch(() =>
      json({
        ...rawPost('chapter-1', {
          topic: 'fastapi',
          topicTitle: 'FastAPI 精读',
          topicOrder: 3,
          topicPart: '教程',
          sourceUrl: 'https://fastapi.tiangolo.com/tutorial/',
        }),
        content: '正文',
      }),
    );

    const post = await getPostBySlug('chapter-1');

    expect(post?.frontmatter.topic).toBe('fastapi');
    expect(post?.frontmatter.topicTitle).toBe('FastAPI 精读');
    expect(post?.frontmatter.topicOrder).toBe(3);
    expect(post?.frontmatter.topicPart).toBe('教程');
    expect(post?.frontmatter.sourceUrl).toBe(
      'https://fastapi.tiangolo.com/tutorial/',
    );
  });
});

describe('extractToc', () => {
  it('只收 2/3 级标题,并生成稳定 id', () => {
    const toc = extractToc(`
# 一级不收录

## 二级标题

正文

### 三级 \`code\`

## 二级标题

\`\`\`ts
## 代码里的井号不是标题
\`\`\`
`);

    expect(toc).toEqual([
      { id: '二级标题', text: '二级标题', depth: 2 },
      { id: '三级-code', text: '三级 code', depth: 3 },
      { id: '二级标题-1', text: '二级标题', depth: 2 },
    ]);
  });

  it('没有标题时返回空数组', () => {
    expect(extractToc('只有正文。')).toEqual([]);
  });
});

describe('estimateReadingMinutes', () => {
  it('至少为 1 分钟', () => {
    expect(estimateReadingMinutes('')).toBe(1);
    expect(estimateReadingMinutes('```ts\nconst a = 1;\n```')).toBe(1);
  });
});
