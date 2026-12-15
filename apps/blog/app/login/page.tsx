import type { Metadata } from 'next';
import Link from 'next/link';

import { safeNextPath } from '@/lib/blog/auth';
import { LoginForm } from './login-form';

export const dynamic = 'force-dynamic';

export const metadata: Metadata = {
  title: '登录',
  robots: { index: false, follow: false },
};

interface LoginPageProps {
  searchParams: Promise<{ next?: string | string[] }>;
}

export default async function LoginPage({ searchParams }: LoginPageProps) {
  const query = await searchParams;
  const rawNext = Array.isArray(query.next) ? query.next[0] : query.next;
  const next = safeNextPath(rawNext);

  return (
    <main className="mx-auto flex w-full max-w-md flex-col px-5 py-20 sm:px-8">
      <p className="font-mono text-[9.5px] uppercase tracking-[0.24em] text-ha-accent-soft">
        Members only
      </p>
      <h1 className="mt-4 font-serif text-[32px] leading-tight text-ha-text">
        登录后查看私有内容
      </h1>
      <p className="mt-3 text-[13.5px] leading-7 text-ha-muted">
        请输入主站账号。未登录访客可以正常阅读所有公开内容。
      </p>
      <LoginForm next={next} />
      <Link
        href="/"
        className="mt-8 font-mono text-[11px] text-ha-muted underline underline-offset-4 transition-colors hover:text-ha-text"
      >
        ← 返回公开博客
      </Link>
    </main>
  );
}
