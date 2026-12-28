import { afterEach, describe, expect, it, vi } from 'vitest';

import { automationsApi } from './automations-api';

function jsonResponse(payload: unknown, status = 200) {
  return {
    ok: status < 400,
    status,
    json: async () => payload,
  };
}

describe('automationsApi', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('列表/详情/触发记录带参请求与 CRUD 路径', async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string) => {
      if (url.includes('/occurrences')) {
        return jsonResponse({ items: [], next_cursor: null });
      }
      if (url.endsWith('/automations')) {
        return jsonResponse({ items: [], next_cursor: null });
      }
      if (url.endsWith('/preview')) return jsonResponse({ next_runs: [] });
      if (url.includes('rotate-token')) return jsonResponse({ id: 't1' });
      if (url.includes('/triggers')) return jsonResponse({ id: 't1' });
      if (url.endsWith('/run')) {
        return jsonResponse({ occurrence_id: 'o1', status: 'pending' });
      }
      if (url.includes('/automations/a1') && url.endsWith('/automations/a1')) {
        return jsonResponse({ id: 'a1' });
      }
      return jsonResponse({ id: 'a1' });
    });
    vi.stubGlobal('fetch', fetchMock);

    await automationsApi.list({ limit: 10, cursor: 'c1', status: 'active' });
    await automationsApi.get('a1');
    await automationsApi.create({
      name: 'n',
      title_template: 't',
      goal_template: 'g',
      triggers: [{ kind: 'api' }],
    });
    await automationsApi.update('a1', { name: 'n2' });
    await automationsApi.archive('a1');
    await automationsApi.pause('a1');
    await automationsApi.resume('a1');
    await automationsApi.runNow('a1');
    await automationsApi.addTrigger('a1', { kind: 'api' });
    await automationsApi.updateTrigger('a1', 't1', { enabled: false });
    await automationsApi.deleteTrigger('a1', 't1');
    await automationsApi.rotateToken('a1', 't1');
    await automationsApi.occurrences('a1', { limit: 20, cursor: 'c2' });
    await automationsApi.preview({
      kind: 'cron',
      cron_expr: '0 8 * * *',
      timezone: 'UTC',
    });

    const calls = fetchMock.mock.calls as [string, RequestInit][];
    const urls = calls.map(([url]) => url);
    expect(urls[0]).toBe(
      '/api/v1/automations?limit=10&cursor=c1&status=active',
    );
    expect(urls).toContain('/api/v1/automations/preview');
    expect(
      urls.some((url) => url.startsWith('/api/v1/automations/a1/occurrences?')),
    ).toBe(true);
    expect(
      calls.some(([url]) => url.endsWith('/triggers/t1/rotate-token')),
    ).toBe(true);
    expect(calls.find(([url]) => url.endsWith('/run'))?.[1].method).toBe(
      'POST',
    );
    expect(
      calls.some(
        ([url, init]) =>
          url === '/api/v1/automations/a1' && init?.method === 'PATCH',
      ),
    ).toBe(true);
    expect(
      calls.filter(([url]) => url === '/api/v1/automations/a1').at(-1)?.[1]
        .method,
    ).toBe('DELETE');
  });

  it('204 删除返回 undefined', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValue({ ok: true, status: 204, json: async () => null }),
    );

    await expect(
      automationsApi.deleteTrigger('a1', 't1'),
    ).resolves.toBeUndefined();
    await expect(automationsApi.archive('a1')).resolves.toBeUndefined();
  });
});
