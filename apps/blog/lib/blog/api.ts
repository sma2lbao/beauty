/**
 * blog-service 公开读 API 的 fetch 客户端。
 *
 * 浏览器不直连 blog-service:所有请求都走 api-gateway 的 /api/blog/*。
 * 这里只在服务端(Server Component / Route Handler)使用,显式声明
 * force-cache + revalidate/tags,发布时由 /api/revalidate 精确失效。
 */

export const BLOG_API_BASE = (
  process.env.BLOG_API_BASE?.trim() || 'http://127.0.0.1:8007/api/blog'
).replace(/\/+$/, '');

export interface ApiDemoMeta {
  repo?: string | null;
  path?: string | null;
  commit?: string | null;
  language?: 'typescript' | 'python' | 'mixed' | null;
  runtime?: string | null;
  run?: string | null;
  port?: number | null;
  status?: 'idea' | 'building' | 'runnable' | 'archived' | null;
  live?: string | null;
}

export interface ApiFrontmatter {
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
  visibility: 'public' | 'private';
  draft: boolean;
  lang: 'ts' | 'python' | 'mixed';
  demo?: ApiDemoMeta | null;
}

export interface ApiPostMeta {
  slug: string;
  frontmatter: ApiFrontmatter;
  readingMinutes: number;
}

export interface ApiPost extends ApiPostMeta {
  content: string;
}

export interface ApiTagCount {
  tag: string;
  count: number;
}

export interface ApiSeriesSummary {
  name: string;
  posts: ApiPostMeta[];
  latestDate: string;
}

export interface ApiTopicSource {
  title?: string | null;
  url?: string | null;
  author?: string | null;
  license?: string | null;
  licenseUrl?: string | null;
  repo?: string | null;
}

export interface ApiTopicSummary {
  slug: string;
  title: string;
  subtitle?: string | null;
  description: string;
  status: 'ongoing' | 'completed' | 'archived';
  kind: 'original' | 'translation' | 'reprint';
  visibility: 'public' | 'private';
  lang: 'ts' | 'python' | 'mixed';
  coverUrl?: string | null;
  postCount: number;
  latestDate?: string | null;
  source?: ApiTopicSource | null;
}

export interface ApiTopicPart {
  name: string | null;
  posts: ApiPostMeta[];
}

export interface ApiTopic extends ApiTopicSummary {
  intro: string;
  parts: ApiTopicPart[];
}

export interface ApiArchiveYear {
  year: string;
  posts: ApiPostMeta[];
}

export interface ApiAdjacent {
  newer: ApiPostMeta | null;
  older: ApiPostMeta | null;
}

export interface FetchPolicy {
  /** 秒;与 Next fetch cache 的 revalidate 对齐 */
  revalidate: number;
  tags: readonly string[];
}

export class BlogApiError extends Error {
  constructor(
    readonly path: string,
    readonly status: number,
  ) {
    super(`[blog] GET ${path} 失败:HTTP ${status}`);
    this.name = 'BlogApiError';
  }
}

function request(
  path: string,
  policy: FetchPolicy,
  accept: string,
): Promise<Response> {
  return fetch(`${BLOG_API_BASE}${path}`, {
    cache: 'force-cache',
    headers: { accept },
    next: { revalidate: policy.revalidate, tags: [...policy.tags] },
  });
}

export async function blogGet<T>(
  path: string,
  policy: FetchPolicy,
): Promise<T> {
  const response = await request(path, policy, 'application/json');
  if (!response.ok) {
    throw new BlogApiError(path, response.status);
  }
  return (await response.json()) as T;
}

/** 404 是业务上的"没有",其余非 2xx 仍然抛错。 */
export async function blogGetOptional<T>(
  path: string,
  policy: FetchPolicy,
): Promise<T | null> {
  const response = await request(path, policy, 'application/json');
  if (response.status === 404) {
    return null;
  }
  if (!response.ok) {
    throw new BlogApiError(path, response.status);
  }
  return (await response.json()) as T;
}

/**
 * 草稿预览:token 由管理端签发,直接透传到 blog-service 校验。
 * 预览必须绕过 ISR/Data Cache,否则未发布内容可能被缓存后泄漏。
 */
export async function blogGetPreview<T>(
  path: string,
  token: string,
  cookie?: string,
): Promise<T> {
  const separator = path.includes('?') ? '&' : '?';
  const response = await fetch(
    `${BLOG_API_BASE}${path}${separator}token=${encodeURIComponent(token)}`,
    {
      cache: 'no-store',
      headers: {
        accept: 'application/json',
        ...(cookie ? { cookie } : {}),
      },
    },
  );
  if (!response.ok) {
    throw new BlogApiError(path, response.status);
  }
  return (await response.json()) as T;
}

export async function blogGetFeed(): Promise<string> {
  const response = await request(
    '/feed.xml',
    { revalidate: 3600, tags: ['blog-feed', 'blog-sitemap'] },
    'application/rss+xml',
  );
  if (!response.ok) {
    throw new BlogApiError('/feed.xml', response.status);
  }
  return response.text();
}
