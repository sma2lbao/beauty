import type { Metadata } from 'next';
import Link from 'next/link';
import { notFound } from 'next/navigation';

import { renderMdx } from '@/lib/blog/mdx';
import { getPrivateTopic } from '@/lib/blog/private';

export const dynamic = 'force-dynamic';

interface PrivateTopicPageProps {
  params: Promise<{ slug: string }>;
}

export async function generateMetadata({
  params,
}: PrivateTopicPageProps): Promise<Metadata> {
  const { slug } = await params;
  const topic = await getPrivateTopic(slug, `/private/topics/${slug}`);
  if (!topic) {
    return { title: '专题不存在', robots: { index: false, follow: false } };
  }
  return {
    title: topic.title,
    description: topic.description,
    robots: { index: false, follow: false },
  };
}

export default async function PrivateTopicPage({
  params,
}: PrivateTopicPageProps) {
  const { slug } = await params;
  const path = `/private/topics/${encodeURIComponent(slug)}`;
  const topic = await getPrivateTopic(slug, path);
  if (!topic) {
    notFound();
  }
  const intro = topic.intro.trim() ? await renderMdx(topic.intro) : null;

  return (
    <article className="mx-auto w-full max-w-4xl px-5 py-12 sm:px-8">
      <header className="border-b border-ha-border pb-8">
        <div className="flex flex-wrap items-center gap-2 font-mono text-[10px] uppercase tracking-[0.18em] text-ha-accent-soft">
          <span>{topic.visibility === 'private' ? '私有专题' : '专题'}</span>
          <span className="text-ha-ghost">·</span>
          <span className="text-ha-faint">{topic.postCount} 章</span>
        </div>
        <h1 className="mt-4 font-serif text-[34px] leading-[1.18] tracking-[-0.02em] text-ha-text sm:text-[44px]">
          {topic.title}
        </h1>
        {topic.subtitle ? (
          <p className="mt-3 text-[15px] leading-7 text-ha-text-2">
            {topic.subtitle}
          </p>
        ) : null}
        <p className="mt-4 text-[14px] leading-7 text-ha-muted">
          {topic.description}
        </p>
      </header>

      {intro ? <div className="prose-post py-10">{intro}</div> : null}

      <section className="border-t border-ha-border pt-8">
        <h2 className="font-mono text-[10px] uppercase tracking-[0.2em] text-ha-dim">
          章节目录
        </h2>
        {topic.parts.length === 0 ? (
          <p className="mt-4 text-[13px] text-ha-dim">还没有可见章节。</p>
        ) : (
          <div className="mt-6 space-y-8">
            {topic.parts.map((part, index) => (
              <div key={part.name ?? `part-${index}`}>
                {part.name ? (
                  <h3 className="font-serif text-[18px] text-ha-text-2">
                    {part.name}
                  </h3>
                ) : null}
                <ol className="mt-3 space-y-2">
                  {part.posts.map((post) => (
                    <li key={post.slug}>
                      <Link
                        href={`/private/posts/${encodeURIComponent(post.slug)}`}
                        className="group flex items-baseline gap-3 rounded border border-transparent px-2 py-1.5 transition-colors hover:border-ha-border hover:bg-ha-panel/40"
                      >
                        <span className="font-mono text-[10px] text-ha-faint">
                          {String(post.frontmatter.topicOrder ?? 0).padStart(
                            2,
                            '0',
                          )}
                        </span>
                        <span className="text-[14px] text-ha-text-2 transition-colors group-hover:text-ha-accent-soft">
                          {post.frontmatter.title}
                        </span>
                      </Link>
                    </li>
                  ))}
                </ol>
              </div>
            ))}
          </div>
        )}
      </section>

      <footer className="mt-12 border-t border-ha-border pt-6">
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
