import { describe, expect, it } from 'vitest';
import { localDay, parseStartedAt, weekdayOf, weekStart } from './time';

const PACIFIC = 'US/Pacific';

function at(text: string): number {
  return Date.parse(text);
}

/** [local day, weekday (0 = Monday), Monday of its week] as Python gives them. */
function calendar(text: string, timeZone: string): [string, number, string] {
  const day = localDay(at(text), timeZone);
  return [day, weekdayOf(day), weekStart(day)];
}

describe('local calendar days', () => {
  it('turns the day at Pacific midnight, not UTC midnight', () => {
    expect(calendar('2026-03-08T07:59:59.999Z', PACIFIC)).toEqual(['2026-03-07', 5, '2026-03-02']);
    expect(calendar('2026-03-08T08:00:00Z', PACIFIC)).toEqual(['2026-03-08', 6, '2026-03-02']);
  });

  it('follows the clocks forward on 2026-03-08 (a 23 hour day)', () => {
    // 01:59 PST is followed by 03:00 PDT; both are still Sunday the 8th.
    expect(calendar('2026-03-08T09:59:59Z', PACIFIC)).toEqual(['2026-03-08', 6, '2026-03-02']);
    expect(calendar('2026-03-08T10:00:00Z', PACIFIC)).toEqual(['2026-03-08', 6, '2026-03-02']);
    // The next midnight is at 07:00 UTC, an hour earlier than the last one.
    expect(calendar('2026-03-09T06:59:59Z', PACIFIC)).toEqual(['2026-03-08', 6, '2026-03-02']);
    expect(calendar('2026-03-09T07:00:00Z', PACIFIC)).toEqual(['2026-03-09', 0, '2026-03-09']);
  });

  it('follows the clocks back on 2026-11-01 (a 25 hour day)', () => {
    expect(calendar('2026-11-01T06:59:59Z', PACIFIC)).toEqual(['2026-10-31', 5, '2026-10-26']);
    expect(calendar('2026-11-01T07:00:00Z', PACIFIC)).toEqual(['2026-11-01', 6, '2026-10-26']);
    // 01:59 PDT is followed by 01:00 PST: the same local hour twice.
    expect(calendar('2026-11-01T08:59:59Z', PACIFIC)).toEqual(['2026-11-01', 6, '2026-10-26']);
    expect(calendar('2026-11-01T09:00:00Z', PACIFIC)).toEqual(['2026-11-01', 6, '2026-10-26']);
    expect(calendar('2026-11-02T07:59:59Z', PACIFIC)).toEqual(['2026-11-01', 6, '2026-10-26']);
    expect(calendar('2026-11-02T08:00:00Z', PACIFIC)).toEqual(['2026-11-02', 0, '2026-11-02']);
  });

  it('keeps a week that starts in one year in that year', () => {
    expect(calendar('2027-01-01T07:59:59Z', PACIFIC)).toEqual(['2026-12-31', 3, '2026-12-28']);
    expect(calendar('2027-01-01T08:00:00Z', PACIFIC)).toEqual(['2027-01-01', 4, '2026-12-28']);
  });

  it('handles zones east of UTC, half-hour offsets and the southern clock change', () => {
    expect(calendar('2026-03-08T18:29:59Z', 'Asia/Kolkata')).toEqual(['2026-03-08', 6, '2026-03-02']);
    expect(calendar('2026-03-08T18:30:00Z', 'Asia/Kolkata')).toEqual(['2026-03-09', 0, '2026-03-09']);
    expect(calendar('2026-04-04T12:59:59Z', 'Australia/Sydney')[0]).toBe('2026-04-04');
    expect(calendar('2026-04-04T13:00:00Z', 'Australia/Sydney')[0]).toBe('2026-04-05');
    expect(calendar('2026-03-28T23:59:59Z', 'Europe/London')[0]).toBe('2026-03-28');
    expect(calendar('2026-03-29T23:00:00Z', 'Europe/London')[0]).toBe('2026-03-30');
    expect(calendar('2024-02-29T23:59:59Z', 'UTC')).toEqual(['2024-02-29', 3, '2024-02-26']);
  });

  it('numbers weekdays from Monday and finds the Monday across a month edge', () => {
    expect(weekdayOf('2026-11-16')).toBe(0);
    expect(weekdayOf('2026-11-22')).toBe(6);
    expect(weekStart('2026-11-16')).toBe('2026-11-16');
    expect(weekStart('2026-11-01')).toBe('2026-10-26');
    expect(weekStart('2024-03-03')).toBe('2024-02-26');
  });
});

describe('parseStartedAt', () => {
  const instant = Date.UTC(2026, 2, 8, 9, 59, 59);

  it('reads Z, explicit offsets and offset-less (UTC) timestamps as one instant', () => {
    expect(parseStartedAt('2026-03-08T09:59:59Z')).toBe(instant);
    expect(parseStartedAt('2026-03-08T09:59:59+00:00')).toBe(instant);
    expect(parseStartedAt('2026-03-08T02:59:59-07:00')).toBe(instant);
    expect(parseStartedAt('2026-03-08T15:29:59+05:30')).toBe(instant);
    expect(parseStartedAt('2026-03-08T09:59:59')).toBe(instant);
    expect(parseStartedAt('2026-03-08 09:59:59')).toBe(instant);
  });

  it('defaults the missing parts of a short timestamp to zero', () => {
    expect(parseStartedAt('2026-03-08T09:59')).toBe(Date.UTC(2026, 2, 8, 9, 59));
    expect(parseStartedAt('2026-03-08')).toBe(Date.UTC(2026, 2, 8));
  });

  it('keeps milliseconds, and microseconds as a fraction of one', () => {
    expect(parseStartedAt('2026-03-08T09:59:59.500Z')).toBe(instant + 500);
    expect(parseStartedAt('2026-03-08T09:59:59.123456Z')).toBeCloseTo(instant + 123.456, 6);
  });

  it('returns null for anything empty or that is not a real date and time', () => {
    for (const value of [
      '',
      null,
      undefined,
      'yesterday',
      '2026-02-30T00:00:00Z',
      '2025-02-29T00:00:00Z',
      '2026-13-01T00:00:00Z',
      '2026-03-08T24:00:00Z',
      '2026-03-08T09:60:00Z',
      '2026-3-8T09:59:59Z',
      '2026-03-08T09:59:59 UTC',
      '2026-03-08T09:59:59+25:00'
    ]) {
      expect(parseStartedAt(value), String(value)).toBeNull();
    }
    expect(parseStartedAt('2024-02-29T00:00:00Z')).toBe(Date.UTC(2024, 1, 29));
  });
});
