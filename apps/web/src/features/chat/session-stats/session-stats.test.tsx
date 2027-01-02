import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type {
  ChatMessage,
  ConversationStats,
  TurnStats,
} from '@/lib/conversations-api';

import { aggregateMessageStats } from './aggregate';
import { ContextUsageBar } from './context-usage-bar';
import { SessionStatsPanel } from './session-stats-popover';
import { TurnStatsLine } from './turn-stats-line';

const conversationStats: ConversationStats = {
  conversation_id: 'c1',
  turns: 3,
  steps: 207,
  model_ms: 904_000,
  tool_ms: 854_000,
  avg_ttft_ms: 2700,
  tps: 311.2,
  tokens: {
    prompt: 1_953_872,
    completion: 23_112,
    total: 1_976_984,
    cache_read: 1_893_888,
    cache_write: 0,
    uncached_input: 59_984,
    cache_hit_rate: 0.97,
    cost_usd: 1.234,
  },
  by_model: [],
  context: {
    used_tokens: 297_000,
    window_tokens: 1_000_000,
    ratio: 0.297,
    breakdown: {
      system_prompt: 8000,
      tool_definitions: 20_100,
      conversation_messages: 214_000,
      other: 54_900,
      estimated: true,
    },
  },
};

const turnStats: TurnStats = {
  model: 'deepseek-chat',
  calls: 2,
  tool_calls: 3,
  ttft_ms: 2700,
  first_text_ms: 3100,
  model_ms: 9040,
  tool_ms: 8540,
  generation_ms: 6200,
  generated_tokens: 1930,
  tps: 311.2,
  tokens: {
    prompt: 14_000,
    completion: 1930,
    total: 15_930,
    cache_read: 13_200,
    cache_write: 0,
    uncached_input: 800,
    cache_hit_rate: 0.943,
    cost_usd: 0.0012,
  },
  context: conversationStats.context,
  by_model: [
    {
      model: 'deepseek-chat',
      calls: 2,
      prompt_tokens: 14_000,
      completion_tokens: 1930,
      total_tokens: 15_930,
      cache_read_tokens: 13_200,
      cache_write_tokens: 0,
      cost_usd: 0.0012,
    },
  ],
};

describe('SessionStatsPanel', () => {
  it('渲染三段统计:会话统计、Token 用量、上下文分项', () => {
    render(<SessionStatsPanel stats={conversationStats} />);
    expect(screen.getByText('会话统计')).toBeTruthy();
    expect(screen.getByText('3 轮 207 步')).toBeTruthy();
    expect(screen.getByText('15分4秒')).toBeTruthy();
    expect(screen.getByText('2.7 秒')).toBeTruthy();
    expect(screen.getByText('311 tok/s')).toBeTruthy();
    expect(screen.getByText('1,976,984 tok')).toBeTruthy();
    expect(screen.getByText('97%')).toBeTruthy();
    expect(screen.getByText('59,984 tok')).toBeTruthy();
    expect(screen.getByText('1,893,888 tok')).toBeTruthy();
    expect(screen.getByText('23,112 tok')).toBeTruthy();
    expect(screen.getByText(/上下文已用\s*30%/)).toBeTruthy();
    expect(screen.getByText('~297K / 1M')).toBeTruthy();
    expect(screen.getByText('系统提示词')).toBeTruthy();
    expect(screen.getByText('工具定义')).toBeTruthy();
    expect(screen.getByText('对话消息')).toBeTruthy();
    expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe(
      '30',
    );
  });

  it('无数据时显示占位而不是 0', () => {
    render(<SessionStatsPanel stats={null} />);
    expect(screen.getAllByText('—').length).toBeGreaterThan(0);
  });
});

describe('TurnStatsLine', () => {
  it('摘要一行,展开显示本轮明细', () => {
    render(<TurnStatsLine stats={turnStats} />);
    expect(
      screen.getByText(/TTFT 2\.7 秒 · 311 tok\/s · 15,930 tok · 缓存 94%/),
    ).toBeTruthy();
    expect(screen.getByText('未缓存输入')).toBeTruthy();
    expect(screen.getByText('800 tok')).toBeTruthy();
    expect(screen.getByText('13,200 tok')).toBeTruthy();
    expect(screen.getByText('模型调用')).toBeTruthy();
    expect(screen.getByText('2 次')).toBeTruthy();
    expect(screen.getByText('工具调用')).toBeTruthy();
    expect(screen.getByText('3 次')).toBeTruthy();
  });
});

describe('ContextUsageBar', () => {
  it('超限时进度条 clamp 到 100,但文案保留实际比例', () => {
    render(
      <ContextUsageBar
        context={{
          used_tokens: 120,
          window_tokens: 100,
          ratio: 1.2,
          breakdown: null,
        }}
      />,
    );
    expect(screen.getByText(/上下文已用\s*120%/)).toBeTruthy();
    expect(screen.getByText('上下文即将占满')).toBeTruthy();
    expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe(
      '100',
    );
  });
});

describe('aggregateMessageStats', () => {
  it('接口失败时用消息 stats 回退聚合同口径结果', () => {
    const first: TurnStats = {
      ...turnStats,
      ttft_ms: 1000,
      generation_ms: 1000,
      generated_tokens: 100,
      tps: 100,
      tool_calls: 2,
      model_ms: 1000,
      tool_ms: 200,
      tokens: {
        prompt: 1000,
        completion: 100,
        total: 1100,
        cache_read: 800,
        cache_write: 0,
        uncached_input: 200,
        cache_hit_rate: 0.8,
        cost_usd: 0.01,
      },
    };
    const second: TurnStats = {
      ...turnStats,
      ttft_ms: null,
      generation_ms: null,
      generated_tokens: 0,
      tps: null,
      tool_calls: 1,
      model_ms: 2000,
      tool_ms: 100,
      tokens: {
        prompt: 2000,
        completion: 200,
        total: 2200,
        cache_read: 0,
        cache_write: 0,
        uncached_input: 2000,
        cache_hit_rate: 0,
        cost_usd: null,
      },
    };
    const messages: ChatMessage[] = [
      {
        id: 'u1',
        conversation_id: 'c1',
        run_id: null,
        role: 'user',
        content: '问题',
        created_at: '2027-01-02T00:00:00Z',
      },
      {
        id: 'a1',
        conversation_id: 'c1',
        run_id: null,
        role: 'assistant',
        content: '答一',
        created_at: '2027-01-02T00:00:01Z',
        stats: first,
      },
      {
        id: 'a2',
        conversation_id: 'c1',
        run_id: null,
        role: 'assistant',
        content: '答二',
        created_at: '2027-01-02T00:00:02Z',
        stats: second,
      },
    ];
    const aggregated = aggregateMessageStats('c1', messages);
    expect(aggregated.turns).toBe(2);
    expect(aggregated.steps).toBe(3);
    expect(aggregated.model_ms).toBe(3000);
    expect(aggregated.tool_ms).toBe(300);
    expect(aggregated.avg_ttft_ms).toBe(1000);
    // 加权:只有第一轮有有效解码时长 → 100 / 1s
    expect(aggregated.tps).toBe(100);
    expect(aggregated.tokens.prompt).toBe(3000);
    expect(aggregated.tokens.cache_read).toBe(800);
    expect(aggregated.tokens.uncached_input).toBe(2200);
    expect(aggregated.tokens.cache_hit_rate).toBeCloseTo(800 / 3000);
    expect(aggregated.tokens.cost_usd).toBeCloseTo(0.01);
    expect(aggregated.context?.used_tokens).toBe(297_000);
  });

  it('混合调用轮次:会话 TPS 用 generated_tokens,不是 completion 总量', () => {
    const mixed: TurnStats = {
      ...turnStats,
      generation_ms: 1000,
      generated_tokens: 100,
      tokens: {
        prompt: 1000,
        completion: 600,
        total: 1600,
        cache_read: 0,
        cache_write: 0,
        uncached_input: 1000,
        cache_hit_rate: 0,
        cost_usd: null,
      },
    };
    const aggregated = aggregateMessageStats('c1', [
      {
        id: 'a1',
        conversation_id: 'c1',
        run_id: null,
        role: 'assistant',
        content: '答',
        created_at: '2027-01-02T00:00:00Z',
        stats: mixed,
      },
    ]);
    expect(aggregated.tps).toBe(100);
  });
});
