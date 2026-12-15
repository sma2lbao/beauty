'use client';

import { useState, type FormEvent } from 'react';

export function LoginForm({ next }: { next: string }) {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPending(true);
    setError(null);
    try {
      const response = await fetch('/api/auth/login', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ email, password }),
      });
      const data = (await response.json().catch(() => ({}))) as {
        message?: string;
      };
      if (!response.ok) {
        setError(data.message ?? '登录失败,请检查邮箱和密码');
        return;
      }
      window.location.assign(next);
    } catch {
      setError('登录服务暂时不可用,请稍后重试');
    } finally {
      setPending(false);
    }
  }

  return (
    <form onSubmit={onSubmit} className="mt-8 space-y-5">
      <label className="block">
        <span className="font-mono text-[10px] uppercase tracking-[0.18em] text-ha-dim">
          Email
        </span>
        <input
          type="email"
          autoComplete="username"
          required
          value={email}
          onChange={(event) => setEmail(event.target.value)}
          className="mt-2 w-full rounded-md border border-ha-border bg-ha-panel/60 px-3 py-2 text-[14px] text-ha-text outline-none transition-colors focus:border-ha-accent/70"
        />
      </label>
      <label className="block">
        <span className="font-mono text-[10px] uppercase tracking-[0.18em] text-ha-dim">
          Password
        </span>
        <input
          type="password"
          autoComplete="current-password"
          required
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          className="mt-2 w-full rounded-md border border-ha-border bg-ha-panel/60 px-3 py-2 text-[14px] text-ha-text outline-none transition-colors focus:border-ha-accent/70"
        />
      </label>
      {error ? (
        <p role="alert" className="text-[12.5px] text-red-400">
          {error}
        </p>
      ) : null}
      <button
        type="submit"
        disabled={pending}
        className="w-full rounded-md border border-ha-accent/60 bg-ha-accent/15 px-4 py-2.5 font-mono text-[11px] uppercase tracking-[0.16em] text-ha-text transition-colors hover:bg-ha-accent/25 disabled:opacity-50"
      >
        {pending ? '登录中…' : '登录'}
      </button>
    </form>
  );
}
