import Link from 'next/link';

import { formatDate } from '@/lib/blog/format';
import type { TopicSummary } from '@/lib/blog/posts';

export const TOPIC_KIND_LABEL: Record<TopicSummary['kind'], string> = {
  original: '原创',
  translation: '翻译',
  reprint: '转载整理',
};

export const TOPIC_STATUS_LABEL: Record<TopicSummary['status'], string> = {
  ongoing: '连载中',
  completed: '已完成',
  archived: '已归档',
};

export function TopicCard({ topic }: { topic: TopicSummary }) {
  return (
    <Link
      href={`/topics/${encodeURIComponent(topic.slug)}`}
      className="group flex flex-col overflow-hidden rounded-lg border border-ha-border bg-ha-panel/40 transition-colors hover:border-ha-accent/50 hover:bg-ha-panel"
    >
      {topic.coverUrl ? (
        <img
          src={topic.coverUrl}
          alt=""
          loading="lazy"
          decoding="async"
          className="aspect-[16/8] w-full border-b border-ha-border object-cover"
        />
      ) : null}
      <div className="flex flex-1 flex-col p-5">
        <div className="flex flex-wrap items-center gap-2 font-mono text-[9.5px] uppercase tracking-[0.16em] text-ha-accent-soft">
          <span>{TOPIC_KIND_LABEL[topic.kind]}</span>
          <span className="text-ha-ghost">·</span>
          <span className="text-ha-faint">
            {TOPIC_STATUS_LABEL[topic.status]}
          </span>
        </div>
        <h2 className="mt-2 font-serif text-[20px] leading-snug tracking-[-0.01em] text-ha-text transition-colors group-hover:text-ha-accent-soft">
          {topic.title}
        </h2>
        {topic.subtitle ? (
          <p className="mt-1 text-[12.5px] text-ha-muted">{topic.subtitle}</p>
        ) : null}
        <p className="mt-2 line-clamp-2 text-[12.5px] leading-6 text-ha-dim">
          {topic.description}
        </p>
        <p className="mt-auto pt-4 font-mono text-[10px] text-ha-faint">
          {topic.postCount} 章
          {topic.latestDate
            ? ` · 更新于 ${formatDate(topic.latestDate)}`
            : null}
        </p>
      </div>
    </Link>
  );
}
