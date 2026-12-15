import {
  BlogApiError,
  blogGet,
  blogGetOptional,
  blogGetPreview,
  type ApiAdjacent,
  type ApiArchiveYear,
  type ApiFrontmatter,
  type ApiPost,
  type ApiPostMeta,
  type ApiSeriesSummary,
  type ApiTagCount,
  type ApiTopic,
  type ApiTopicPart,
  type ApiTopicSource,
  type ApiTopicSummary,
} from './api';
import { postFrontmatterSchema, type PostFrontmatter } from './schema';

export interface PostMeta {
  slug: string;
  frontmatter: PostFrontmatter;
  readingMinutes: number;
}

export interface Post extends PostMeta {
  content: string;
}

export interface TagCount {
  tag: string;
  count: number;
}

export interface SeriesSummary {
  name: string;
  posts: PostMeta[];
  latestDate: string;
}

export interface ArchiveYear {
  year: string;
  posts: PostMeta[];
}

export interface TopicSource {
  title: string | null;
  url: string | null;
  author: string | null;
  license: string | null;
  licenseUrl: string | null;
  repo: string | null;
}

export interface TopicSummary {
  slug: string;
  title: string;
  subtitle: string | null;
  description: string;
  status: ApiTopicSummary['status'];
  kind: ApiTopicSummary['kind'];
  visibility: ApiTopicSummary['visibility'];
  lang: ApiTopicSummary['lang'];
  coverUrl: string | null;
  postCount: number;
  latestDate: string | null;
  source: TopicSource | null;
}

export interface TopicPart {
  name: string | null;
  posts: PostMeta[];
}

export interface Topic extends TopicSummary {
  intro: string;
  parts: TopicPart[];
}

const SLUG_PATTERN = /^[a-z0-9][a-z0-9-]*$/;
const PAGE_SIZE = 100;

/** 列表/详情/相邻文章:变化频繁,1 分钟内合并回源。 */
const CONTENT_POLICY = { revalidate: 60, tags: ['blog-posts'] } as const;
/** 标签/系列/归档首页:聚合结果,5 分钟。 */
const TAXONOMY_POLICY = {
  revalidate: 300,
  tags: [
    'blog-posts',
    'blog-taxonomy',
    'blog-series',
    'blog-topics',
    'blog-archive',
  ],
} as const;
/** 专题落地页与文章页侧栏:60s + 单专题 tag。 */
const TOPIC_POLICY = {
  revalidate: 60,
  tags: ['blog-topics', 'blog-posts'],
} as const;

/**
 * 丢弃 demo 中显式的 null:早期导入把 YAML 空值写成了 JSON null,
 * 而 zod 的 `.optional()` 只接受字段缺省。
 */
function toDemoMeta(
  raw: ApiFrontmatter['demo'],
): Record<string, unknown> | undefined {
  if (!raw) {
    return undefined;
  }
  const entries = Object.entries(raw).filter(
    ([, value]) => value !== null && value !== undefined,
  );
  return entries.length > 0 ? Object.fromEntries(entries) : undefined;
}

export function toFrontmatter(raw: ApiFrontmatter): PostFrontmatter {
  const parsed = postFrontmatterSchema.safeParse({
    title: raw.title,
    description: raw.description,
    date: raw.date,
    updated: raw.updated ?? undefined,
    tags: raw.tags,
    series: raw.series ?? undefined,
    seriesOrder: raw.seriesOrder ?? undefined,
    topic: raw.topic ?? undefined,
    topicTitle: raw.topicTitle ?? undefined,
    topicOrder: raw.topicOrder ?? undefined,
    topicPart: raw.topicPart ?? undefined,
    sourceUrl: raw.sourceUrl ?? undefined,
    visibility: raw.visibility ?? 'public',
    draft: raw.draft,
    lang: raw.lang,
    demo: toDemoMeta(raw.demo),
  });

  if (!parsed.success) {
    const detail = parsed.error.issues
      .map((issue) => `${issue.path.join('.') || '(root)'}: ${issue.message}`)
      .join('; ');
    throw new Error(`[blog] 服务端返回的 frontmatter 无效: ${detail}`);
  }

  return parsed.data;
}

export function toPostMeta(raw: ApiPostMeta): PostMeta {
  return {
    slug: raw.slug,
    frontmatter: toFrontmatter(raw.frontmatter),
    readingMinutes: raw.readingMinutes,
  };
}

function toTopicSource(
  raw: ApiTopicSource | null | undefined,
): TopicSource | null {
  if (!raw) {
    return null;
  }
  return {
    title: raw.title ?? null,
    url: raw.url ?? null,
    author: raw.author ?? null,
    license: raw.license ?? null,
    licenseUrl: raw.licenseUrl ?? null,
    repo: raw.repo ?? null,
  };
}

export function toTopicSummary(raw: ApiTopicSummary): TopicSummary {
  return {
    slug: raw.slug,
    title: raw.title,
    subtitle: raw.subtitle ?? null,
    description: raw.description,
    status: raw.status,
    kind: raw.kind,
    visibility: raw.visibility ?? 'public',
    lang: raw.lang,
    coverUrl: raw.coverUrl ?? null,
    postCount: raw.postCount,
    latestDate: raw.latestDate ?? null,
    source: toTopicSource(raw.source),
  };
}

export function toTopic(raw: ApiTopic): Topic {
  const parts: TopicPart[] = raw.parts.map((part: ApiTopicPart) => ({
    name: part.name ?? null,
    posts: part.posts.map(toPostMeta),
  }));
  return { ...toTopicSummary(raw), intro: raw.intro, parts };
}

/** 把按部/篇分组的章节拍平,供上一章/下一章与侧栏序号使用。 */
export function flattenTopicChapters(topic: Topic): PostMeta[] {
  return topic.parts.flatMap((part) => part.posts);
}

export async function getAllPosts(): Promise<PostMeta[]> {
  const posts: PostMeta[] = [];

  for (let offset = 0; ; offset += PAGE_SIZE) {
    const page = await blogGet<ApiPostMeta[]>(
      `/posts?limit=${PAGE_SIZE}&offset=${offset}`,
      CONTENT_POLICY,
    );
    posts.push(...page.map(toPostMeta));
    if (page.length < PAGE_SIZE) {
      return posts;
    }
  }
}

export async function getPostBySlug(slug: string): Promise<Post | null> {
  if (!SLUG_PATTERN.test(slug)) {
    return null;
  }

  const raw = await blogGetOptional<ApiPost>(
    `/posts/${encodeURIComponent(slug)}`,
    {
      revalidate: CONTENT_POLICY.revalidate,
      tags: [`blog-post:${slug}`, 'blog-posts'],
    },
  );
  if (!raw) {
    return null;
  }

  return { ...toPostMeta(raw), content: raw.content };
}

/**
 * 草稿/归档预览:token 无效(403)或文章不存在(404)都返回 null,
 * 页面统一显示"预览链接无效";网络/服务错误仍然抛出。
 */
export async function getPostForPreview(
  slug: string,
  token: string,
  cookie?: string,
): Promise<Post | null> {
  if (!SLUG_PATTERN.test(slug) || !token) {
    return null;
  }

  try {
    const raw = await blogGetPreview<ApiPost>(
      `/preview/posts/${encodeURIComponent(slug)}`,
      token,
      cookie,
    );
    return { ...toPostMeta(raw), content: raw.content };
  } catch (error) {
    if (
      error instanceof BlogApiError &&
      (error.status === 401 || error.status === 403 || error.status === 404)
    ) {
      return null;
    }
    throw error;
  }
}

export async function getAdjacentPosts(slug: string): Promise<{
  newer: PostMeta | null;
  older: PostMeta | null;
}> {
  if (!SLUG_PATTERN.test(slug)) {
    return { newer: null, older: null };
  }

  const raw = await blogGetOptional<ApiAdjacent>(
    `/posts/${encodeURIComponent(slug)}/adjacent`,
    {
      revalidate: CONTENT_POLICY.revalidate,
      tags: [`blog-post:${slug}`, 'blog-posts'],
    },
  );

  return {
    newer: raw?.newer ? toPostMeta(raw.newer) : null,
    older: raw?.older ? toPostMeta(raw.older) : null,
  };
}

export async function getAllTags(): Promise<TagCount[]> {
  const raw = await blogGet<ApiTagCount[]>('/tags', TAXONOMY_POLICY);
  return raw.map(({ tag, count }) => ({ tag, count }));
}

export async function getPostsByTag(tag: string): Promise<PostMeta[]> {
  const raw = await blogGet<ApiPostMeta[]>(
    `/tags/${encodeURIComponent(tag)}/posts`,
    TAXONOMY_POLICY,
  );
  return raw.map(toPostMeta);
}

export async function getAllSeries(): Promise<SeriesSummary[]> {
  const raw = await blogGet<ApiSeriesSummary[]>('/series', TAXONOMY_POLICY);
  return raw.map(({ name, posts, latestDate }) => ({
    name,
    posts: posts.map(toPostMeta),
    latestDate,
  }));
}

export async function getAllTopics(): Promise<TopicSummary[]> {
  const raw = await blogGet<ApiTopicSummary[]>('/topics', TAXONOMY_POLICY);
  return raw.map(toTopicSummary);
}

/** 专题不存在或已归档时返回 null(页面静默退化,不 404 章节)。 */
export async function getTopic(slug: string): Promise<Topic | null> {
  if (!SLUG_PATTERN.test(slug)) {
    return null;
  }
  const raw = await blogGetOptional<ApiTopic>(
    `/topics/${encodeURIComponent(slug)}`,
    {
      revalidate: TOPIC_POLICY.revalidate,
      tags: [...TOPIC_POLICY.tags, `blog-topic:${slug}`],
    },
  );
  return raw ? toTopic(raw) : null;
}

export async function getArchive(): Promise<ArchiveYear[]> {
  const raw = await blogGet<ApiArchiveYear[]>('/archive', TAXONOMY_POLICY);
  return raw.map(({ year, posts }) => ({
    year,
    posts: posts.map(toPostMeta),
  }));
}

export function estimateReadingMinutes(content: string): number {
  const text = content
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/!\[[^\]]*\]\([^)]*\)/g, ' ');
  const cjk = (text.match(/[\u4e00-\u9fff]/g) ?? []).length;
  const words = text
    .replace(/[\u4e00-\u9fff]/g, ' ')
    .trim()
    .split(/\s+/)
    .filter(Boolean).length;

  return Math.max(1, Math.ceil(cjk / 350 + words / 220));
}
