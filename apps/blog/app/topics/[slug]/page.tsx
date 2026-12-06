import type { Metadata } from 'next';
import Link from 'next/link';
import { notFound } from 'next/navigation';

import { TopicOutline } from '@/components/topic-outline';
import { TopicSourceBlock } from '@/components/topic-source';
import { TOPIC_KIND_LABEL, TOPIC_STATUS_LABEL } from '@/components/topic-card';
import { formatDate } from '@/lib/blog/format';
import { renderMdx } from '@/lib/blog/mdx';
import { flattenTopicChapters, getTopic } from '@/lib/blog/posts';

export const dynamic = 'force-dynamic';

interface TopicPageProps {
  params: Promise<{ slug: string }>;
}

export async function generateMetadata({
  params,
}: TopicPageProps): Promise<Metadata> {
  const topic = await getTopic((await params).slug);
  if (!topic) {
    return {};
  }
  return {
    title: topic.title,
    description: topic.description,
    alternates: { canonical: `/topics/${topic.slug}` },
    openGraph: {
      type: 'article',
      title: topic.title,
      description: topic.description,
      url: `/topics/${topic.slug}`,
      images: topic.coverUrl ? [{ url: topic.coverUrl }] : undefined,
    },
  };
}

export default async function TopicPage({ params }: TopicPageProps) {
  const topic = await getTopic((await params).slug);
  if (!topic) {
    notFound();
  }

  const chapters = flattenTopicChapters(topic);
  const firstChapter = chapters[0] ?? null;
  const intro = topic.intro.trim() ? await renderMdx(topic.intro) : null;

  return (
    <article className="mx-auto w-full max-w-5xl px-5 sm:px-8">
      <header className="border-b border-ha-border py-12 sm:py-16">
        <div className="flex flex-wrap items-center gap-2 font-mono text-[9.5px] uppercase tracking-[0.2em] text-ha-accent-soft">
          <span>{TOPIC_KIND_LABEL[topic.kind]}</span>
          <span className="text-ha-ghost">·</span>
          <span className="text-ha-faint">
            {TOPIC_STATUS_LABEL[topic.status]}
          </span>
          <span className="text-ha-ghost">·</span>
          <span className="text-ha-faint">{topic.lang}</span>
        </div>

        <h1 className="mt-4 max-w-[840px] font-serif text-[34px] leading-[1.18] tracking-[-0.02em] text-ha-text sm:text-[46px]">
          {topic.title}
        </h1>
        {topic.subtitle ? (
          <p className="mt-3 max-w-[720px] text-[16px] leading-7 text-ha-text-2">
            {topic.subtitle}
          </p>
        ) : null}
        <p className="mt-4 max-w-[680px] text-[14px] leading-7 text-ha-muted">
          {topic.description}
        </p>

        <div className="mt-6 flex flex-wrap items-center gap-x-4 gap-y-2 font-mono text-[10.5px] text-ha-dim">
          <span>{topic.postCount} 章</span>
          {topic.latestDate ? (
            <>
              <span aria-hidden>·</span>
              <span>更新于 {formatDate(topic.latestDate)}</span>
            </>
          ) : null}
          {firstChapter ? (
            <Link
              href={`/posts/${firstChapter.slug}`}
              className="ml-auto rounded border border-ha-border-strong px-3 py-1.5 text-ha-text-2 transition-colors hover:border-ha-accent/60 hover:text-ha-text"
            >
              开始阅读 →
            </Link>
          ) : null}
        </div>
      </header>

      <div className="grid gap-10 py-10 lg:grid-cols-[minmax(0,1fr)_220px] lg:gap-14">
        <div className="min-w-0">
          <TopicSourceBlock source={topic.source} className="mb-8" />
          {intro ? (
            <div className="prose-post">{intro}</div>
          ) : (
            <p className="text-[13.5px] leading-7 text-ha-muted">
              这个专题还没有写导读,可以直接从下面的目录开始。
            </p>
          )}

          <section className="mt-12 border-t border-ha-border pt-8">
            <h2 className="font-mono text-[10px] uppercase tracking-[0.2em] text-ha-dim">
              章节目录
            </h2>
            {chapters.length === 0 ? (
              <p className="mt-4 text-[13px] text-ha-dim">
                章节还在整理中,发布后会出现在这里。
              </p>
            ) : (
              <div className="mt-5">
                <TopicOutline parts={topic.parts} />
              </div>
            )}
          </section>
        </div>

        <aside className="order-first lg:order-last">
          <nav aria-label="专题信息" className="lg:sticky lg:top-24">
            <p className="font-mono text-[9.5px] uppercase tracking-[0.2em] text-ha-faint">
              关于专题
            </p>
            <dl className="mt-4 space-y-3 text-[12px] text-ha-muted">
              <div>
                <dt className="font-mono text-[10px] text-ha-faint">类型</dt>
                <dd className="mt-0.5">{TOPIC_KIND_LABEL[topic.kind]}</dd>
              </div>
              <div>
                <dt className="font-mono text-[10px] text-ha-faint">状态</dt>
                <dd className="mt-0.5">{TOPIC_STATUS_LABEL[topic.status]}</dd>
              </div>
              <div>
                <dt className="font-mono text-[10px] text-ha-faint">章节</dt>
                <dd className="mt-0.5">{topic.postCount} 章</dd>
              </div>
              {topic.latestDate ? (
                <div>
                  <dt className="font-mono text-[10px] text-ha-faint">更新</dt>
                  <dd className="mt-0.5">{formatDate(topic.latestDate)}</dd>
                </div>
              ) : null}
            </dl>
            <Link
              href="/topics"
              className="mt-6 inline-block font-mono text-[10.5px] text-ha-dim underline underline-offset-4 transition-colors hover:text-ha-text-2"
            >
              ← 全部专题
            </Link>
          </nav>
        </aside>
      </div>
    </article>
  );
}
