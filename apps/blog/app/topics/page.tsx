import type { Metadata } from 'next';

import { TopicCard } from '@/components/topic-card';
import { getAllTopics } from '@/lib/blog/posts';

export const dynamic = 'force-dynamic';

export const metadata: Metadata = {
  title: '专题',
  description:
    '按技术栈成体系整理的深度专题:导读、分章目录、来源与许可,像读一本书一样读技术文档。',
  alternates: { canonical: '/topics' },
};

export default async function TopicsPage() {
  const topics = await getAllTopics();

  return (
    <div className="mx-auto w-full max-w-5xl px-5 py-14 sm:px-8 sm:py-20">
      <p className="font-mono text-[9.5px] uppercase tracking-[0.22em] text-ha-accent-soft">
        topics / deep dives
      </p>
      <h1 className="mt-4 font-serif text-[34px] tracking-[-0.02em] text-ha-text sm:text-[42px]">
        专题
      </h1>
      <p className="mt-3 max-w-[620px] text-[13.5px] leading-7 text-ha-muted">
        把一个技术栈读透:按篇与章组织的长内容,带导读、来源与许可。
        适合官方文档精读、书籍伴读与成体系的实践记录。
      </p>

      {topics.length === 0 ? (
        <p className="py-20 text-center text-[13px] text-ha-dim">
          还没有公开的专题。
        </p>
      ) : (
        <div className="mt-10 grid gap-4 sm:grid-cols-2">
          {topics.map((topic) => (
            <TopicCard key={topic.slug} topic={topic} />
          ))}
        </div>
      )}
    </div>
  );
}
