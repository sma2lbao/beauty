import Link from 'next/link';

import type { TopicPart } from '@/lib/blog/posts';

function pad(value: number): string {
  return String(value).padStart(2, '0');
}

function OutlineList({
  parts,
  currentSlug,
  compact,
}: {
  parts: TopicPart[];
  currentSlug?: string;
  compact?: boolean;
}) {
  // 章节序号是跨部连续的:偏移量由前面的部累加得到,纯计算、不改状态。
  const offsetOf = (partIndex: number): number =>
    parts
      .slice(0, partIndex)
      .reduce((total, part) => total + part.posts.length, 0);

  return (
    <ol className={compact ? 'space-y-1' : 'space-y-4'}>
      {parts.map((part, partIndex) => {
        const offset = offsetOf(partIndex);
        return (
          <li key={part.name ?? `part-${partIndex}`}>
            {part.name ? (
              <p className="font-mono text-[9px] uppercase tracking-[0.18em] text-ha-faint">
                {part.name}
              </p>
            ) : null}
            <ol className={compact ? 'mt-1 space-y-0.5' : 'mt-2 space-y-1'}>
              {part.posts.map((post, postIndex) => {
                const current = post.slug === currentSlug;
                return (
                  <li key={post.slug}>
                    <Link
                      href={`/posts/${post.slug}`}
                      aria-current={current ? 'page' : undefined}
                      className={[
                        'flex gap-2 rounded px-2 py-1 text-[12px] leading-5 transition-colors',
                        current
                          ? 'bg-ha-accent/15 text-ha-text'
                          : 'text-ha-dim hover:bg-ha-panel hover:text-ha-text-2',
                      ].join(' ')}
                    >
                      <span className="shrink-0 font-mono text-[10px] text-ha-faint">
                        {pad(offset + postIndex + 1)}
                      </span>
                      <span className="min-w-0">{post.frontmatter.title}</span>
                    </Link>
                  </li>
                );
              })}
            </ol>
          </li>
        );
      })}
    </ol>
  );
}

export function TopicOutline({
  parts,
  currentSlug,
}: {
  parts: TopicPart[];
  currentSlug?: string;
}) {
  if (parts.length === 0) {
    return null;
  }

  return (
    <nav aria-label="专题目录">
      <p className="font-mono text-[9.5px] uppercase tracking-[0.2em] text-ha-faint">
        专题目录
      </p>
      <div className="mt-3 hidden lg:block">
        <OutlineList parts={parts} currentSlug={currentSlug} />
      </div>
      <details className="mt-3 lg:hidden">
        <summary className="cursor-pointer rounded border border-ha-border px-3 py-2 text-[12px] text-ha-muted">
          展开专题目录
        </summary>
        <div className="mt-3">
          <OutlineList parts={parts} currentSlug={currentSlug} compact />
        </div>
      </details>
    </nav>
  );
}
