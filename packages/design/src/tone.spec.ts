import { describe, expect, it } from 'vitest';

import { toneClass, toneClasses } from './tone.js';

describe('tone', () => {
  it('toneClass 拼出语义类名,默认 neutral', () => {
    expect(toneClass('soft', 'danger')).toBe('bd-tone-soft--danger');
    expect(toneClass('dot')).toBe('bd-tone-dot--neutral');
  });

  it('toneClasses 一次取齐五个变体', () => {
    expect(toneClasses('success')).toEqual({
      solid: 'bd-tone-solid--success',
      soft: 'bd-tone-soft--success',
      outline: 'bd-tone-outline--success',
      text: 'bd-tone-text--success',
      dot: 'bd-tone-dot--success',
    });
    expect(toneClasses().text).toBe('bd-tone-text--neutral');
  });
});
