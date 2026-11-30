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

const SLUG_PATTERN = /^[a-z0-9][a-z0-9-]*$/;
const PAGE_SIZE = 100;

/** 列表/详情/相邻文章:变化频繁,1 分钟内合并回源。 */
const CONTENT_POLICY = { revalidate: 60, tags: ['blog-posts'] } as const;
/** 标签/系列/归档首页:聚合结果,5 分钟。 */
const TAXONOMY_POLICY = {
  revalidate: 300,
  tags: ['blog-posts', 'blog-taxonomy', 'blog-series', 'blog-archive'],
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

function toFrontmatter(raw: ApiFrontmatter): PostFrontmatter {
  const parsed = postFrontmatterSchema.safeParse({
    title: raw.title,
    description: raw.description,
    date: raw.date,
    updated: raw.updated ?? undefined,
    tags: raw.tags,
    series: raw.series ?? undefined,
    seriesOrder: raw.seriesOrder ?? undefined,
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

function toPostMeta(raw: ApiPostMeta): PostMeta {
  return {
    slug: raw.slug,
    frontmatter: toFrontmatter(raw.frontmatter),
    readingMinutes: raw.readingMinutes,
  };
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
): Promise<Post | null> {
  if (!SLUG_PATTERN.test(slug) || !token) {
    return null;
  }

  try {
    const raw = await blogGetPreview<ApiPost>(
      `/preview/posts/${encodeURIComponent(slug)}`,
      token,
    );
    return { ...toPostMeta(raw), content: raw.content };
  } catch (error) {
    if (
      error instanceof BlogApiError &&
      (error.status === 403 || error.status === 404)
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
