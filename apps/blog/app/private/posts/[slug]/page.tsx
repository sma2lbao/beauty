import type { Metadata } from 'next';
import Link from 'next/link';
import { notFound } from 'next/navigation';

import { formatDateLong } from '@/lib/blog/format';
import { renderMdx } from '@/lib/blog/mdx';
import { getPrivatePost } from '@/lib/blog/private';

export const dynamic = 'force-dynamic';

interface PrivatePostPageProps {
  params: Promise<{ slug: string }>;
}

export async function generateMetadata({
  params,
}: PrivatePostPageProps): Promise<Metadata> {
  const { slug } = await params;
  const post = await getPrivatePost(slug, `/private/posts/${slug}`);
  if (!post) {
    return { title: '文章不存在', robots: { index: false, follow: false } };
  }
  return {
    title: post.frontmatter.title,
    description: post.frontmatter.description,
    robots: { index: false, follow: false },
  };
}

export default async function PrivatePostPage({
  params,
}: PrivatePostPageProps) {
  const { slug } = await params;
  const path = `/private/posts/${encodeURIComponent(slug)}`;
  const post = await getPrivatePost(slug, path);
  if (!post) {
    notFound();
  }
  const content = await renderMdx(post.content);
  const { frontmatter } = post;

  return (
    <article className="mx-auto w-full max-w-3xl px-5 py-12 sm:px-8">
      <header className="border-b border-ha-border pb-8">
        <div className="flex flex-wrap items-center gap-2 font-mono text-[10px] uppercase tracking-[0.18em] text-ha-accent-soft">
          <span>私有内容</span>
          {frontmatter.topic ? (
            <>
              <span className="text-ha-ghost">·</span>
              <Link
                href={`/private/topics/${encodeURIComponent(frontmatter.topic)}`}
                className="transition-colors hover:text-ha-text"
              >
                {frontmatter.topicTitle ?? frontmatter.topic}
              </Link>
            </>
          ) : null}
        </div>
        <h1 className="mt-4 font-serif text-[34px] leading-[1.18] tracking-[-0.02em] text-ha-text sm:text-[44px]">
          {frontmatter.title}
        </h1>
        <p className="mt-4 text-[14px] leading-7 text-ha-muted">
          {frontmatter.description}
        </p>
        <p className="mt-4 font-mono text-[10.5px] text-ha-dim">
          {formatDateLong(frontmatter.date)} · {post.readingMinutes} min
        </p>
      </header>
      <div className="prose-post py-10">{content}</div>
      <footer className="flex flex-wrap items-center justify-between gap-4 border-t border-ha-border pt-6">
        <div className="flex flex-wrap gap-2">
          {frontmatter.tags.map((tag) => (
            <span
              key={tag}
              className="rounded-full border border-ha-border px-2 py-0.5 font-mono text-[10px] text-ha-dim"
            >
              #{tag}
            </span>
          ))}
        </div>
        <Link
          href="/private"
          className="font-mono text-[11px] text-ha-accent-soft underline underline-offset-4"
        >
          ← 返回私有内容
        </Link>
      </footer>
    </article>
  );
}
