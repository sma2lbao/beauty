import type { Metadata } from 'next';
import Link from 'next/link';
import { notFound } from 'next/navigation';
import { cookies } from 'next/headers';

import { PostToc } from '@/components/post-toc';
import { TopicOutline } from '@/components/topic-outline';
import { renderMdx } from '@/lib/blog/mdx';
import { formatDateLong } from '@/lib/blog/format';
import {
  flattenTopicChapters,
  getAdjacentPosts,
  getPostBySlug,
  getPostForPreview,
  getTopic,
} from '@/lib/blog/posts';
import { extractToc } from '@/lib/blog/toc';
import { blogConfig } from '@/blog.config';

/** 内容来自 blog-service,按请求渲染,fetch 层负责缓存与失效。 */
export const dynamic = 'force-dynamic';

interface PostPageProps {
  params: Promise<{ slug: string }>;
  searchParams: Promise<{ preview?: string | string[] }>;
}

function previewTokenFrom(value: string | string[] | undefined): string | null {
  const token = Array.isArray(value) ? value[0] : value;
  return token?.trim() || null;
}

function PreviewNotice() {
  return (
    <article className="mx-auto w-full max-w-3xl px-5 py-24 sm:px-8">
      <p className="font-mono text-[9.5px] uppercase tracking-[0.18em] text-ha-accent-soft">
        Preview
      </p>
      <h1 className="mt-3 font-serif text-[28px] leading-tight text-ha-text">
        预览链接无效或已过期
      </h1>
      <p className="mt-4 text-[14px] leading-7 text-ha-muted">
        请在管理端重新生成预览链接;草稿不会出现在公开列表、RSS 或站点地图中。
      </p>
      <Link
        href="/"
        className="mt-8 inline-block font-mono text-[11px] text-ha-accent-soft underline underline-offset-4"
      >
        ← 返回博客首页
      </Link>
    </article>
  );
}

export async function generateMetadata({
  params,
  searchParams,
}: PostPageProps): Promise<Metadata> {
  const [{ slug }, query] = await Promise.all([params, searchParams]);
  const previewToken = previewTokenFrom(query.preview);
  const session = (await cookies()).get('blog_session')?.value;
  const post = previewToken
    ? await getPostForPreview(
        slug,
        previewToken,
        session ? `bm_session=${session}` : undefined,
      )
    : await getPostBySlug(slug);
  if (!post) {
    return previewToken
      ? {
          title: '预览链接无效或已过期',
          robots: { index: false, follow: false },
        }
      : {};
  }

  const metadata: Metadata = {
    title: post.frontmatter.title,
    description: post.frontmatter.description,
    alternates: { canonical: `/posts/${slug}` },
    openGraph: {
      type: 'article',
      title: post.frontmatter.title,
      description: post.frontmatter.description,
      url: `/posts/${slug}`,
      publishedTime: post.frontmatter.date,
      modifiedTime: post.frontmatter.updated ?? post.frontmatter.date,
      tags: post.frontmatter.tags,
    },
  };
  if (!previewToken) {
    return metadata;
  }
  // 预览页不参与搜索索引,也不声明公开 canonical。
  return {
    ...metadata,
    alternates: undefined,
    robots: { index: false, follow: false },
  };
}

export default async function PostPage({
  params,
  searchParams,
}: PostPageProps) {
  const [{ slug }, query] = await Promise.all([params, searchParams]);
  const previewToken = previewTokenFrom(query.preview);
  const preview = previewToken !== null;
  const session = (await cookies()).get('blog_session')?.value;
  const post = previewToken
    ? await getPostForPreview(
        slug,
        previewToken,
        session ? `bm_session=${session}` : undefined,
      )
    : await getPostBySlug(slug);

  if (!post) {
    if (preview) {
      return <PreviewNotice />;
    }
    notFound();
  }

  const toc = extractToc(post.content);
  const adjacent = preview
    ? { newer: null, older: null }
    : await getAdjacentPosts(slug);
  const content = await renderMdx(post.content);
  const { frontmatter } = post;
  // 专题上下文:专题归档/删除时 getTopic 返回 null,页面静默退化为普通文章。
  const topic =
    !preview && frontmatter.topic ? await getTopic(frontmatter.topic) : null;
  const topicChapters = topic ? flattenTopicChapters(topic) : [];
  const currentIndex = topicChapters.findIndex(
    (chapter) => chapter.slug === slug,
  );
  const previousChapter =
    currentIndex > 0 ? topicChapters[currentIndex - 1] : null;
  const nextChapter =
    currentIndex >= 0 && currentIndex + 1 < topicChapters.length
      ? topicChapters[currentIndex + 1]
      : null;
  const canonical = `${blogConfig.siteUrl}/posts/${slug}`;

  return (
    <article className="mx-auto w-full max-w-5xl px-5 sm:px-8">
      {preview ? (
        <div className="mt-6 rounded-lg border border-ha-accent/40 bg-ha-panel/60 px-4 py-3 font-mono text-[10.5px] leading-5 text-ha-muted">
          <span className="text-ha-accent-soft">预览模式</span>
          {' · '}
          这篇文章尚未发布(或已下线),链接仅供审阅,请勿公开分享。
        </div>
      ) : null}

      <header className="border-b border-ha-border py-12 sm:py-16">
        <div className="flex flex-wrap items-center gap-2 font-mono text-[9.5px] uppercase tracking-[0.18em] text-ha-accent-soft">
          {topic ? (
            <Link
              href={`/topics/${encodeURIComponent(topic.slug)}`}
              className="transition-colors hover:text-ha-text"
            >
              {topic.title}
            </Link>
          ) : frontmatter.series ? (
            <Link
              href={`/series/${encodeURIComponent(frontmatter.series)}`}
              className="transition-colors hover:text-ha-text"
            >
              {frontmatter.series}
            </Link>
          ) : (
            <span>{frontmatter.lang}</span>
          )}
          {topic && frontmatter.topicPart ? (
            <span className="text-ha-faint">/ {frontmatter.topicPart}</span>
          ) : null}
          {(topic ? frontmatter.topicOrder : frontmatter.seriesOrder) ? (
            <span className="text-ha-faint">
              /{' '}
              {String(
                topic ? frontmatter.topicOrder : frontmatter.seriesOrder,
              ).padStart(2, '0')}
            </span>
          ) : null}
        </div>

        <h1 className="mt-4 max-w-[820px] font-serif text-[34px] leading-[1.18] tracking-[-0.02em] text-ha-text sm:text-[46px]">
          {frontmatter.title}
        </h1>
        <p className="mt-5 max-w-[680px] text-[14.5px] leading-7 text-ha-muted">
          {frontmatter.description}
        </p>

        <div className="mt-7 flex flex-wrap items-center gap-x-4 gap-y-2 font-mono text-[10.5px] text-ha-dim">
          <time dateTime={frontmatter.date}>
            {formatDateLong(frontmatter.date)}
          </time>
          <span aria-hidden>·</span>
          <span>{post.readingMinutes} 分钟</span>
          {frontmatter.updated ? (
            <>
              <span aria-hidden>·</span>
              <span>更新于 {formatDateLong(frontmatter.updated)}</span>
            </>
          ) : null}
          {frontmatter.sourceUrl ? (
            <>
              <span aria-hidden>·</span>
              <a
                href={frontmatter.sourceUrl}
                target="_blank"
                rel="noreferrer noopener"
                className="underline underline-offset-4 transition-colors hover:text-ha-text-2"
              >
                原文 ↗
              </a>
            </>
          ) : null}
          <a
            href={canonical}
            className="ml-auto hidden text-ha-faint transition-colors hover:text-ha-text-2 sm:inline"
          >
            永久链接
          </a>
        </div>

        <div className="mt-4 flex flex-wrap gap-2">
          {frontmatter.tags.map((tag) => (
            <Link
              key={tag}
              href={`/tags/${encodeURIComponent(tag)}`}
              className="rounded-full border border-ha-border px-2.5 py-0.5 font-mono text-[10px] text-ha-dim transition-colors hover:border-ha-accent/60 hover:text-ha-text-2"
            >
              #{tag}
            </Link>
          ))}
        </div>
      </header>

      <div
        className={
          topic
            ? 'grid gap-10 py-10 lg:grid-cols-[210px_minmax(0,1fr)] lg:gap-12'
            : 'grid gap-10 py-10 lg:grid-cols-[minmax(0,1fr)_200px] lg:gap-14'
        }
      >
        {topic ? (
          <aside className="order-first lg:sticky lg:top-20 lg:max-h-[calc(100svh-6rem)] lg:overflow-y-auto">
            <TopicOutline parts={topic.parts} currentSlug={slug} />
            <div className="mt-8">
              <PostToc items={toc} />
            </div>
          </aside>
        ) : null}
        <div className="min-w-0">
          {frontmatter.demo ? (
            <aside className="mb-8 rounded-lg border border-ha-border bg-ha-panel/50 p-4">
              <p className="font-mono text-[9.5px] uppercase tracking-[0.18em] text-ha-accent-soft">
                Lab / {frontmatter.demo.status}
              </p>
              <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 font-mono text-[11px] text-ha-muted">
                {frontmatter.demo.runtime ? (
                  <span>runtime: {frontmatter.demo.runtime}</span>
                ) : null}
                {frontmatter.demo.run ? (
                  <span>
                    run:{' '}
                    <code className="text-ha-text-2">
                      {frontmatter.demo.run}
                    </code>
                  </span>
                ) : null}
                {frontmatter.demo.port ? (
                  <span>port: {frontmatter.demo.port}</span>
                ) : null}
              </div>
              {frontmatter.demo.live ? (
                <a
                  href={frontmatter.demo.live}
                  className="mt-3 inline-block text-[12px] text-ha-accent-soft underline underline-offset-4"
                >
                  打开在线演示 ↗
                </a>
              ) : null}
            </aside>
          ) : null}

          <div className="prose-post">{content}</div>

          <footer className="mt-14 border-t border-ha-border pt-6">
            <p className="text-[12px] leading-6 text-ha-dim">
              笔记会随实践继续修订;发现错误,欢迎在仓库里开 issue。
            </p>
            {topic ? (
              <div className="mt-6 grid gap-3 sm:grid-cols-2">
                {previousChapter ? (
                  <Link
                    href={`/posts/${previousChapter.slug}`}
                    className="group rounded-lg border border-ha-border p-4 transition-colors hover:border-ha-accent/50"
                  >
                    <span className="font-mono text-[9.5px] uppercase tracking-[0.16em] text-ha-faint">
                      ← 上一章
                    </span>
                    <span className="mt-2 block font-serif text-[16px] text-ha-text-2 group-hover:text-ha-text">
                      {previousChapter.frontmatter.title}
                    </span>
                  </Link>
                ) : (
                  <span />
                )}
                {nextChapter ? (
                  <Link
                    href={`/posts/${nextChapter.slug}`}
                    className="group rounded-lg border border-ha-border p-4 text-right transition-colors hover:border-ha-accent/50"
                  >
                    <span className="font-mono text-[9.5px] uppercase tracking-[0.16em] text-ha-faint">
                      下一章 →
                    </span>
                    <span className="mt-2 block font-serif text-[16px] text-ha-text-2 group-hover:text-ha-text">
                      {nextChapter.frontmatter.title}
                    </span>
                  </Link>
                ) : null}
              </div>
            ) : (
              <div className="mt-6 grid gap-3 sm:grid-cols-2">
                {adjacent.newer ? (
                  <Link
                    href={`/posts/${adjacent.newer.slug}`}
                    className="group rounded-lg border border-ha-border p-4 transition-colors hover:border-ha-accent/50"
                  >
                    <span className="font-mono text-[9.5px] uppercase tracking-[0.16em] text-ha-faint">
                      ← 更新
                    </span>
                    <span className="mt-2 block font-serif text-[16px] text-ha-text-2 group-hover:text-ha-text">
                      {adjacent.newer.frontmatter.title}
                    </span>
                  </Link>
                ) : (
                  <span />
                )}
                {adjacent.older ? (
                  <Link
                    href={`/posts/${adjacent.older.slug}`}
                    className="group rounded-lg border border-ha-border p-4 text-right transition-colors hover:border-ha-accent/50"
                  >
                    <span className="font-mono text-[9.5px] uppercase tracking-[0.16em] text-ha-faint">
                      更早 →
                    </span>
                    <span className="mt-2 block font-serif text-[16px] text-ha-text-2 group-hover:text-ha-text">
                      {adjacent.older.frontmatter.title}
                    </span>
                  </Link>
                ) : null}
              </div>
            )}
          </footer>
        </div>

        {!topic ? (
          <aside className="order-first lg:order-last">
            <PostToc items={toc} />
          </aside>
        ) : null}
      </div>
    </article>
  );
}
