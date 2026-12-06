import type { TopicSource } from '@/lib/blog/posts';

const LINK_CLASS =
  'text-ha-accent-soft underline underline-offset-4 decoration-ha-accent-soft/40 transition-colors hover:text-ha-text';

/**
 * 转载/翻译的来源与许可声明。专题页放在导读上方,章节页只显示"原文链接"。
 */
export function TopicSourceBlock({
  source,
  className,
}: {
  source: TopicSource | null;
  className?: string;
}) {
  if (
    !source ||
    (!source.title &&
      !source.url &&
      !source.author &&
      !source.license &&
      !source.repo)
  ) {
    return null;
  }

  return (
    <aside
      className={[
        'rounded-lg border border-ha-border bg-ha-panel/40 px-4 py-3',
        className ?? '',
      ].join(' ')}
    >
      <p className="font-mono text-[9.5px] uppercase tracking-[0.18em] text-ha-accent-soft">
        Source / License
      </p>
      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[12px] leading-6 text-ha-muted">
        {source.title ? (
          <span className="text-ha-text-2">{source.title}</span>
        ) : null}
        {source.author ? <span>作者:{source.author}</span> : null}
        {source.license ? (
          <span>
            许可:
            {source.licenseUrl ? (
              <a
                href={source.licenseUrl}
                target="_blank"
                rel="noreferrer noopener"
                className={LINK_CLASS}
              >
                {source.license} ↗
              </a>
            ) : (
              source.license
            )}
          </span>
        ) : null}
        {source.url ? (
          <a
            href={source.url}
            target="_blank"
            rel="noreferrer noopener"
            className={LINK_CLASS}
          >
            原文 ↗
          </a>
        ) : null}
        {source.repo ? (
          <a
            href={source.repo}
            target="_blank"
            rel="noreferrer noopener"
            className={LINK_CLASS}
          >
            仓库 ↗
          </a>
        ) : null}
      </div>
    </aside>
  );
}
