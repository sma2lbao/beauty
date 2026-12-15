import type { Metadata } from 'next';
import Link from 'next/link';

import { LogoutButton } from '@/components/logout-button';
import { formatDate } from '@/lib/blog/format';
import { getPrivatePosts, getPrivateTopics } from '@/lib/blog/private';

export const dynamic = 'force-dynamic';

export const metadata: Metadata = {
  title: '私有内容',
  robots: { index: false, follow: false },
};

export default async function PrivatePage() {
  const [posts, topics] = await Promise.all([
    getPrivatePosts(),
    getPrivateTopics(),
  ]);
  const privateTopicSlugs = new Set(
    topics
      .filter((topic) => topic.visibility === 'private')
      .map((topic) => topic.slug),
  );

  return (
    <div className="mx-auto w-full max-w-5xl px-5 py-12 sm:px-8">
      <header className="flex flex-wrap items-start justify-between gap-4 border-b border-ha-border pb-8">
        <div>
          <p className="font-mono text-[9.5px] uppercase tracking-[0.24em] text-ha-accent-soft">
            Members only
          </p>
          <h1 className="mt-3 font-serif text-[34px] leading-tight text-ha-text">
            私有内容
          </h1>
          <p className="mt-2 text-[13px] leading-6 text-ha-muted">
            此处展示当前登录账号可见的全部已发布内容,包含公开与私有部分。
          </p>
        </div>
        <LogoutButton />
      </header>

      <section className="border-b border-ha-border py-10">
        <h2 className="font-mono text-[10px] uppercase tracking-[0.2em] text-ha-dim">
          专题 / {topics.length}
        </h2>
        {topics.length === 0 ? (
          <p className="mt-6 text-[13px] text-ha-dim">还没有可见专题。</p>
        ) : (
          <div className="mt-5 grid gap-3 sm:grid-cols-2">
            {topics.map((topic) => (
              <Link
                key={topic.slug}
                href={`/private/topics/${encodeURIComponent(topic.slug)}`}
                className="rounded-lg border border-ha-border bg-ha-panel/40 p-4 transition-colors hover:border-ha-accent/50 hover:bg-ha-panel"
              >
                <div className="flex items-center gap-2 font-mono text-[9.5px] uppercase tracking-[0.16em] text-ha-accent-soft">
                  <span>
                    {topic.visibility === 'private' ? '私有' : '公开'}
                  </span>
                  <span className="text-ha-ghost">·</span>
                  <span className="text-ha-faint">{topic.postCount} 章</span>
                </div>
                <h3 className="mt-2 font-serif text-[20px] text-ha-text">
                  {topic.title}
                </h3>
                <p className="mt-2 line-clamp-2 text-[12.5px] leading-6 text-ha-dim">
                  {topic.description}
                </p>
              </Link>
            ))}
          </div>
        )}
      </section>

      <section className="py-10">
        <h2 className="font-mono text-[10px] uppercase tracking-[0.2em] text-ha-dim">
          文章 / {posts.length}
        </h2>
        {posts.length === 0 ? (
          <p className="mt-6 text-[13px] text-ha-dim">还没有可见文章。</p>
        ) : (
          <div className="mt-3">
            {posts.map((post) => {
              const isPrivate =
                post.frontmatter.visibility === 'private' ||
                (post.frontmatter.topic
                  ? privateTopicSlugs.has(post.frontmatter.topic)
                  : false);
              return (
                <article
                  key={post.slug}
                  className="border-b border-ha-border py-5"
                >
                  <div className="flex flex-wrap items-center gap-2 font-mono text-[10px] text-ha-dim">
                    {isPrivate ? (
                      <span className="text-ha-accent-soft">私有</span>
                    ) : null}
                    <time dateTime={post.frontmatter.date}>
                      {formatDate(post.frontmatter.date)}
                    </time>
                    <span className="text-ha-ghost">·</span>
                    <span>{post.readingMinutes} min</span>
                  </div>
                  <h3 className="mt-2 font-serif text-[22px] leading-snug text-ha-text">
                    <Link
                      href={`/private/posts/${encodeURIComponent(post.slug)}`}
                      className="transition-colors hover:text-ha-accent-soft"
                    >
                      {post.frontmatter.title}
                    </Link>
                  </h3>
                  <p className="mt-2 max-w-[680px] text-[13px] leading-6 text-ha-muted">
                    {post.frontmatter.description}
                  </p>
                </article>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}
