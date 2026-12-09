import { describe, expect, it } from 'vitest';
import { memberColor, memberSlots } from './palette.js';

const ids = (n: number) => Array.from({ length: n }, (_, i) => `p${i}`);

describe('memberSlots', () => {
  it('gives a roster that fits the palette one fixed slot per member', () => {
    const slots = memberSlots(ids(6), ['p4', 'p1']);
    expect([...slots.values()]).toEqual([0, 1, 2, 3, 4, 5]);
  });

  it('colours a big roster by selection, in roster order', () => {
    const slots = memberSlots(ids(12), ['p9', 'p2', 'p5']);
    expect(slots.get('p2')).toBe(0);
    expect(slots.get('p5')).toBe(1);
    expect(slots.get('p9')).toBe(2);
    expect(slots.get('p0')).toBeNull();
  });

  it('never repeats a hue: a ninth selected member gets no slot', () => {
    const slots = memberSlots(ids(10), ids(10));
    expect(slots.get('p7')).toBe(7);
    expect(slots.get('p8')).toBeNull();
    expect(slots.get('p9')).toBeNull();
  });
});

describe('memberColor', () => {
  it('maps a slot to its series colour and no slot to context gray', () => {
    expect(memberColor(0)).toBe('var(--s1)');
    expect(memberColor(7)).toBe('var(--s8)');
    expect(memberColor(null)).toBe('var(--context)');
    expect(memberColor(8)).toBe('var(--context)');
  });
});
