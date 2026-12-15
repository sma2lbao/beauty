'use client';

import { useState } from 'react';

export function LogoutButton() {
  const [pending, setPending] = useState(false);

  async function logout() {
    setPending(true);
    try {
      await fetch('/api/auth/logout', { method: 'POST' });
    } finally {
      window.location.assign('/');
    }
  }

  return (
    <button
      type="button"
      onClick={logout}
      disabled={pending}
      className="rounded border border-ha-border px-3 py-1.5 font-mono text-[10.5px] text-ha-muted transition-colors hover:border-ha-accent/60 hover:text-ha-text disabled:opacity-50"
    >
      {pending ? '退出中…' : '退出登录'}
    </button>
  );
}
