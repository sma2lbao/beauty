import Link from 'next/link';

import { BrandTile } from '@/components/brand';
import { ThemeToggle } from '@/components/theme-toggle';
import { blogConfig } from '@/blog.config';

export function SiteHeader() {
  return (
    <header className="sticky top-0 z-40 border-b border-ha-border/80 bg-ha-bg/85 backdrop-blur-md">
      <div className="mx-auto flex max-w-5xl flex-col gap-2 px-5 py-3 sm:h-16 sm:flex-row sm:items-center sm:justify-between sm:gap-6 sm:px-8 sm:py-0">
        <Link href="/" className="group flex items-center gap-2.5">
          <BrandTile size={28} />
          <span className="font-serif text-[17px] tracking-[-0.01em] text-ha-text">
            学习笔记
          </span>
          <span className="hidden font-mono text-[9px] uppercase tracking-[0.22em] text-ha-faint transition-colors group-hover:text-ha-dim sm:inline">
            notes
          </span>
        </Link>

        <nav
          aria-label="博客导航"
          className="flex items-center justify-between gap-3 text-[12.5px] text-ha-muted sm:justify-end sm:gap-5"
        >
          {blogConfig.nav.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              className="transition-colors hover:text-ha-text"
            >
              {item.label}
            </Link>
          ))}
          <a
            href={blogConfig.mainSiteUrl}
            className="hidden items-center gap-1 border-l border-ha-border pl-5 transition-colors hover:text-ha-text sm:inline-flex"
          >
            官网 <span aria-hidden>↗</span>
          </a>
          <ThemeToggle />
        </nav>
      </div>
    </header>
  );
}
