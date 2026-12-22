// Insights: what goes with winning, and how stats relate across game modes.
//
// A faithful port of the bot's insights.py, over the same per-match rows as
// trends. Each function answers one question:
//
// - winFactors - which stats differ most between your wins and losses?
// - winRateByLevel - do you win more when a given stat is high?
// - relationship - does stat X (in one mode) move with stat Y (in another)?
// - warmupEffect - do you play better after deathmatch warm-up?
// - breakdown - how does a stat split by map, agent, weekday or fatigue?
//
// Everything here describes association in one player's own history. None of
// it proves cause, and small samples are noisy, so every result carries its
// sample size and the callers refuse to draw conclusions below the MIN_*
// thresholds.

import { pyRound } from './round';
import {
  STATS, STAT_KEYS, accumulate, modeLabel, rowContributes, totalsContribute
} from './trends';
import type { Row, Stat, StatKey, TimedRow } from './trends';

/** Stats that can explain a result. Win rate is the outcome itself. */
export const FACTOR_STATS: readonly StatKey[] = STAT_KEYS.filter((k) => k !== 'win');

// Smallest group sizes worth reporting.
/** Wins and losses each, per factor. */
export const MIN_GROUP_GAMES = 5;
/** Decided games to split into three levels. */
export const MIN_LEVEL_GAMES = 12;
/** Games in every level before it gets a verdict. */
export const MIN_PER_LEVEL_GAMES = 4;
/** Points for a correlation. */
export const MIN_POINTS = 6;
/** Warmed-up and cold games each. */
export const MIN_WARMUP_GAMES = 4;

/** A practice game counts as a warm-up for a match starting within this window (ms). */
export const WARMUP_WINDOW = 2 * 3_600_000;
export const WARMUP_MODES: ReadonlySet<string> = new Set(['deathmatch', 'teamdeathmatch']);
/** A break this long starts a new play session, for "game N of the session" (ms). */
export const SESSION_GAP = 3 * 3_600_000;

/** A stat's value in one match; null when the match lacks its inputs. */
export function gameValue(stat: Stat, row: Row): number | null {
  return stat.compute(accumulate([row]));
}

/** A stat over several matches, from summed counts. */
export function pooled(stat: Stat, rows: readonly Row[]): number | null {
  return rows.length ? stat.compute(accumulate(rows)) : null;
}

/** Left-to-right float sum, as Python's `sum()` before 3.12 (the bot runs 3.9). */
function sum(values: readonly number[]): number {
  let total = 0;
  for (const value of values) total += value;
  return total;
}

function mean(values: readonly number[]): number {
  return sum(values) / values.length;
}

function variance(values: readonly number[]): number {
  if (values.length < 2) return 0;
  const m = mean(values);
  return sum(values.map((v) => (v - m) * (v - m))) / (values.length - 1);
}

// ---------------------------------------------------------------------------
// Win factors
// ---------------------------------------------------------------------------

/**
 * Whether a per-game effect and the pooled levels point opposite ways.
 *
 * The effect compares the average game in wins with the average game in
 * losses, while the pooled levels weigh every count, so one huge game can
 * flip the pooled direction. A gap that rounds to nothing on the card
 * cannot visibly contradict anything, so it never disagrees.
 */
export function directionsDisagree(effect: number, gap: number, stat: Stat): boolean {
  if (effect === 0 || pyRound(gap, stat.decimals) === 0) return false;
  return effect > 0 !== gap > 0;
}

export interface Factor {
  stat: StatKey;
  /** Stat pooled over wins. */
  in_wins: number;
  /** Stat pooled over losses. */
  in_losses: number;
  /** Wins carrying the stat's inputs (the pool's games). */
  wins: number;
  losses: number;
  /**
   * Standardised gap between wins and losses; +/-Infinity for complete
   * separation (see {@link winFactors}).
   */
  effect: number;
  /** in_wins - in_losses. */
  gap: number;
  /** Every win shares one value and every loss another: no finite d. */
  separated: boolean;
  /** The per-game gap and the pooled levels point opposite ways. */
  mixed: boolean;
}

/** Sort key descending, keeping the input order of equal keys (Python's reverse=True). */
function descending(a: number, b: number): number {
  return a > b ? -1 : a < b ? 1 : 0;
}

/**
 * Stats ranked by how sharply they separate wins from losses.
 *
 * The ranking uses a standardised effect size (Cohen's d over per-game
 * values): the gap between the average win and the average loss, in units of
 * the stat's own game-to-game spread. That makes a 3-point headshot gap and a
 * 0.3 K/D gap comparable. Levels shown to the reader are pooled from counts
 * over every game carrying the stat's inputs, including games whose own
 * value is undefined (a deathless game's kills still pool).
 *
 * When every win shares one value and every loss another, the spread is
 * zero and no finite d exists: that is complete separation, reported with
 * an infinite effect of the right sign rather than silently dropped. The
 * same constant on both sides still separates nothing and is left out.
 */
export function winFactors(
  rows: readonly Row[],
  statKeys: readonly StatKey[] = FACTOR_STATS
): Factor[] {
  const wins = rows.filter((r) => r.won === 1);
  const losses = rows.filter((r) => r.won === 0);
  if (Math.min(wins.length, losses.length) < MIN_GROUP_GAMES) return [];

  const winTotals = wins.map((r) => accumulate([r]));
  const lossTotals = losses.map((r) => accumulate([r]));
  const factors: Factor[] = [];
  for (const key of statKeys) {
    const stat = STATS[key];
    const wVals = winTotals.map((t) => stat.compute(t)).filter((v) => v !== null);
    const lVals = lossTotals.map((t) => stat.compute(t)).filter((v) => v !== null);
    if (wVals.length < MIN_GROUP_GAMES || lVals.length < MIN_GROUP_GAMES) continue;
    const spread = Math.sqrt(
      ((wVals.length - 1) * variance(wVals) + (lVals.length - 1) * variance(lVals)) /
        (wVals.length + lVals.length - 2)
    );
    const wMean = mean(wVals);
    const lMean = mean(lVals);
    let effect: number;
    if (spread === 0) {
      if (wMean === lMean) continue;
      effect = wMean > lMean ? Infinity : -Infinity;
    } else {
      effect = (wMean - lMean) / spread;
    }
    // The pooled levels take every game carrying the stat's inputs, not
    // only those with a defined single-game value.
    const wonPool = wins.filter((_, i) => totalsContribute(key, winTotals[i]));
    const lostPool = losses.filter((_, i) => totalsContribute(key, lossTotals[i]));
    const inWins = stat.compute(accumulate(wonPool));
    const inLosses = stat.compute(accumulate(lostPool));
    if (inWins === null || inLosses === null) continue;
    const gap = inWins - inLosses;
    factors.push({
      stat: key,
      in_wins: inWins,
      in_losses: inLosses,
      wins: wonPool.length,
      losses: lostPool.length,
      effect,
      gap,
      separated: !Number.isFinite(effect),
      mixed: directionsDisagree(effect, gap, stat)
    });
  }
  factors.sort((a, b) => descending(Math.abs(a.effect), Math.abs(b.effect)));
  return factors;
}

/** Plain-language size of a standardised wins-vs-losses gap. */
export function effectLabel(effect: number): string {
  if (effect === Infinity || effect === -Infinity) return 'complete separation';
  const size = Math.abs(effect);
  if (size < 0.2) return 'no real difference';
  if (size < 0.5) return 'small difference';
  if (size < 0.8) return 'clear difference';
  return 'big difference';
}

// ---------------------------------------------------------------------------
// Win rate by level of a stat
// ---------------------------------------------------------------------------

export interface Level {
  /** 'Low' / 'Middle' / 'High'. */
  label: string;
  /** Stat range of the games in this level. */
  low: number;
  high: number;
  games: number;
  wins: number;
  /** wins / games * 100. */
  win_rate: number;
}

/**
 * Win rate in your low, middle and high games for a stat.
 *
 * The three tie-safe levels aim at thirds of *your own* games, so "High"
 * means high for you; equal values always share a level, so the levels can
 * be very uneven and are only called thirds when their sizes nearly match.
 * Returns [] below MIN_LEVEL_GAMES decided games with the stat, or when
 * the stat varies too little to form three levels. Callers must not draw a
 * verdict while any level holds under MIN_PER_LEVEL_GAMES games.
 */
export function winRateByLevel(rows: readonly Row[], statKey: StatKey): Level[] {
  const stat = STATS[statKey];
  const games: { value: number; won: number }[] = [];
  for (const row of rows) {
    if (row.won == null) continue;
    const value = gameValue(stat, row);
    if (value !== null) games.push({ value, won: row.won });
  }
  games.sort((a, b) => a.value - b.value);
  if (games.length < MIN_LEVEL_GAMES) return [];
  const n = games.length;
  const values = games.map((g) => g.value);
  // Games with the same value must share a level: splitting a tie would put
  // them in "Low" or "High" arbitrarily and invent a pattern. Each cut moves
  // to the nearest boundary between two different values.
  const third = Math.floor(n / 3);
  const cuts = [0, tieSafeCut(values, third), tieSafeCut(values, n - third), n];
  if (!(cuts[0] < cuts[1] && cuts[1] < cuts[2] && cuts[2] < cuts[3])) return [];
  return ['Low', 'Middle', 'High'].map((label, i) => {
    const chunk = games.slice(cuts[i], cuts[i + 1]);
    const wins = chunk.filter((g) => g.won).length;
    return {
      label,
      low: chunk[0].value,
      high: chunk[chunk.length - 1].value,
      games: chunk.length,
      wins,
      win_rate: (wins / chunk.length) * 100
    };
  });
}

/**
 * The position nearest `index` in sorted `values` that does not separate two
 * equal values.
 */
function tieSafeCut(values: readonly number[], index: number): number {
  let down = index;
  while (0 < down && down < values.length && values[down - 1] === values[down]) down -= 1;
  let up = index;
  while (0 < up && up < values.length && values[up - 1] === values[up]) up += 1;
  return index - down <= up - index ? down : up;
}

// ---------------------------------------------------------------------------
// Relationship between two stats
// ---------------------------------------------------------------------------

export type XY = [x: number, y: number];

export interface Relationship {
  points: XY[];
  /** What one point is: 'game' or 'day'. */
  unit: 'game' | 'day';
  /** Pearson correlation, null below MIN_POINTS. */
  r: number | null;
  /** Least-squares line y = slope * x + intercept. */
  slope: number | null;
  intercept: number | null;
}

export function pearson(points: readonly XY[]): number | null {
  if (points.length < 2) return null;
  const xs = points.map((p) => p[0]);
  const ys = points.map((p) => p[1]);
  const mx = mean(xs);
  const my = mean(ys);
  const sxx = sum(xs.map((x) => (x - mx) * (x - mx)));
  const syy = sum(ys.map((y) => (y - my) * (y - my)));
  if (sxx === 0 || syy === 0) return null;
  return sum(points.map(([x, y]) => (x - mx) * (y - my))) / Math.sqrt(sxx * syy);
}

/**
 * Pair stat X in `xMode` with stat Y in `yMode`.
 *
 * Within one mode each point is a game. Across modes a single game can't
 * carry both, so each point is a calendar day on which both modes were
 * played: that day's X against that day's Y. Win rate is all-or-nothing in
 * a single game, so it is always paired per day too. `rows` must come
 * from trends.filterRows (they need `_day`).
 */
export function relationship(
  rows: readonly TimedRow[],
  xStat: StatKey,
  xMode: string,
  yStat: StatKey,
  yMode: string
): Relationship {
  const sx = STATS[xStat];
  const sy = STATS[yStat];
  const points: XY[] = [];
  let unit: 'game' | 'day';
  if (xMode === yMode && xStat !== 'win' && yStat !== 'win') {
    unit = 'game';
    for (const row of rows) {
      if (row.mode !== xMode) continue;
      const totals = accumulate([row]);
      const x = sx.compute(totals);
      const y = sy.compute(totals);
      if (x !== null && y !== null) points.push([x, y]);
    }
  } else {
    unit = 'day';
    const days = new Map<string, Map<string, TimedRow[]>>();
    for (const row of rows) {
      if (row.mode !== xMode && row.mode !== yMode) continue;
      let day = days.get(row._day);
      if (!day) days.set(row._day, (day = new Map()));
      const modeRows = day.get(row.mode);
      if (modeRows) modeRows.push(row);
      else day.set(row.mode, [row]);
    }
    // 'YYYY-MM-DD' strings sort in date order.
    for (const key of [...days.keys()].sort()) {
      const day = days.get(key) as Map<string, TimedRow[]>;
      const xRows = day.get(xMode) ?? [];
      const yRows = day.get(yMode) ?? [];
      if (!xRows.length || !yRows.length) continue;
      const xTotals = accumulate(xRows);
      const yTotals = xMode === yMode ? xTotals : accumulate(yRows);
      const x = sx.compute(xTotals);
      const y = sy.compute(yTotals);
      if (x !== null && y !== null) points.push([x, y]);
    }
  }

  let r: number | null = null;
  let slope: number | null = null;
  let intercept: number | null = null;
  if (points.length >= MIN_POINTS) {
    r = pearson(points);
    if (r !== null) {
      const xs = points.map((p) => p[0]);
      const ys = points.map((p) => p[1]);
      const mx = mean(xs);
      const my = mean(ys);
      slope =
        sum(points.map(([x, y]) => (x - mx) * (y - my))) /
        sum(xs.map((x) => (x - mx) * (x - mx)));
      intercept = my - slope * mx;
    }
  }
  return { points, unit, r, slope, intercept };
}

/** Plain-language strength and direction of a correlation. */
export function correlationLabel(r: number | null): string {
  if (r === null) return 'not enough data';
  const size = Math.abs(r);
  if (size < 0.2) return 'no clear link';
  const strength = size < 0.4 ? 'weak' : size < 0.6 ? 'moderate' : 'strong';
  return `${strength} ${r > 0 ? 'positive' : 'negative'} link`;
}

// ---------------------------------------------------------------------------
// Warm-up effect
// ---------------------------------------------------------------------------

export const WARMUP_STATS: readonly StatKey[] = ['win', 'hs', 'kd', 'acs', 'adr'];

export interface WarmupMetric {
  stat: StatKey;
  warm: number | null;
  cold: number | null;
  warm_games: number;
  cold_games: number;
}

export interface Warmup {
  warm_games: number;
  cold_games: number;
  metrics: WarmupMetric[];
  unknown_games: number;
}

/** Python's `bisect.bisect_left` over a sorted array of numbers. */
function bisectLeft(sorted: readonly number[], value: number): number {
  let low = 0;
  let high = sorted.length;
  while (low < high) {
    const middle = (low + high) >> 1;
    if (sorted[middle] < value) low = middle + 1;
    else high = middle;
  }
  return low;
}

/**
 * Compare `mode` games played after a practice warm-up with cold ones.
 *
 * A game is "warmed up" when a deathmatch or team deathmatch started within
 * WARMUP_WINDOW before it. `rows` must hold every mode (the practice
 * games are the evidence) and come from trends.filterRows.
 * Targets need `practice_covered` for the full lookback; other targets
 * are unknown, excluded from both cohorts and counted separately.
 */
export function warmupEffect(rows: readonly TimedRow[], mode: string): Warmup {
  const practice = rows
    .filter((r) => r.mode != null && WARMUP_MODES.has(r.mode))
    .map((r) => r._t)
    .sort((a, b) => a - b);
  const warm: TimedRow[] = [];
  const cold: TimedRow[] = [];
  let unknown = 0;
  for (const row of rows) {
    if (row.mode !== mode) continue;
    if (!row.practice_covered) {
      unknown += 1;
      continue;
    }
    const start = row._t;
    const previous = bisectLeft(practice, start) - 1;
    const warmed = previous >= 0 && practice[previous] >= start - WARMUP_WINDOW;
    (warmed ? warm : cold).push(row);
  }

  const eligible = (key: StatKey, cohort: readonly TimedRow[]): TimedRow[] => {
    // Deathless games contribute real counts to pooled K/D even though
    // their individual quotient is undefined.
    if (key === 'kd' || key === 'kda') {
      const fields =
        key === 'kda' ? (['kills', 'deaths', 'assists'] as const) : (['kills', 'deaths'] as const);
      return cohort.filter((r) => fields.every((f) => r[f] != null));
    }
    return cohort.filter((r) => gameValue(STATS[key], r) !== null);
  };

  const metrics = WARMUP_STATS.map((key): WarmupMetric => {
    const measuredWarm = eligible(key, warm);
    const measuredCold = eligible(key, cold);
    return {
      stat: key,
      warm: STATS[key].compute(accumulate(measuredWarm)),
      cold: STATS[key].compute(accumulate(measuredCold)),
      warm_games: measuredWarm.length,
      cold_games: measuredCold.length
    };
  });
  return { warm_games: warm.length, cold_games: cold.length, metrics, unknown_games: unknown };
}

// ---------------------------------------------------------------------------
// Breakdown by a dimension
// ---------------------------------------------------------------------------

export const DIMENSIONS = {
  map: 'Map',
  agent: 'Agent',
  session: 'Game of the session',
  weekday: 'Day of the week'
} as const;
export type Dimension = keyof typeof DIMENSIONS;

const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'] as const;
const SESSION_LABELS = ['1st', '2nd', '3rd', '4th', '5th+'] as const;

export interface Group {
  label: string;
  value: number | null;
  /** Games carrying the stat's inputs (eligible games). */
  games: number;
}

/**
 * Zero-based position of each (time-ordered) row within its play session.
 *
 * A new session starts when the gap between two game *starts* reaches
 * SESSION_GAP (game durations are not stored, so this is start-to-start,
 * not the break between games). Positions follow the rows handed in, so
 * callers that want sessions spanning modes pass every mode's rows; see
 * {@link annotateSessionPositions}.
 */
function sessionPositions(rows: readonly TimedRow[]): number[] {
  const positions: number[] = [];
  let previous: number | null = null;
  let position = 0;
  for (const row of rows) {
    position = previous === null || row._t - previous >= SESSION_GAP ? 0 : position + 1;
    positions.push(position);
    previous = row._t;
  }
  return positions;
}

/**
 * Stamp each row with its `_session_pos` within its play session.
 *
 * Sessions span modes and ranges: pass the player's full time-ordered
 * history in every mode, then trim. The stamped rows keep the position
 * their full history gives them, so the first game inside a range is not
 * relabelled the first game of a session that began before it.
 */
export function annotateSessionPositions(rows: readonly TimedRow[]): void {
  const positions = sessionPositions(rows);
  rows.forEach((row, i) => {
    row._session_pos = positions[i];
  });
}

/**
 * A stat split by map, agent, position in the play session or weekday.
 *
 * Maps and agents are ordered best first; the ordered dimensions keep their
 * natural order. `rows` must be one mode's rows from trends.filterRows.
 * A group's `games` counts only games carrying the stat's inputs, so
 * thresholds and the displayed sample never credit unmeasured games. The
 * session dimension uses `_session_pos` stamps when every row carries
 * one (see {@link annotateSessionPositions}), and otherwise derives
 * positions from `rows` alone.
 */
export function breakdown(
  rows: readonly TimedRow[],
  dimension: Dimension,
  statKey: StatKey
): Group[] {
  const stat = STATS[statKey];
  const buckets = new Map<string, TimedRow[]>();
  const add = (label: string, row: TimedRow): void => {
    const bucket = buckets.get(label);
    if (bucket) bucket.push(row);
    else buckets.set(label, [row]);
  };
  let order: string[] | null;
  if (dimension === 'session') {
    const stamped = rows.map((row) => row._session_pos);
    const positions = stamped.every((p) => p != null)
      ? (stamped as number[])
      : sessionPositions(rows);
    rows.forEach((row, i) => {
      add(SESSION_LABELS[Math.min(positions[i], SESSION_LABELS.length - 1)], row);
    });
    order = SESSION_LABELS.filter((label) => buckets.has(label));
  } else if (dimension === 'weekday') {
    for (const row of rows) add(WEEKDAYS[row._weekday], row);
    order = WEEKDAYS.filter((label) => buckets.has(label));
  } else {
    for (const row of rows) add(row[dimension] || 'Unknown', row);
    order = null;
  }

  const groups = new Map<string, Group>();
  for (const [label, members] of buckets) {
    groups.set(label, {
      label,
      value: pooled(stat, members),
      games: members.filter((r) => rowContributes(statKey, r)).length
    });
  }
  if (order !== null) return order.map((label) => groups.get(label) as Group);
  // Best first, groups without a value last, ties by label.
  const sign = stat.higher_is_better ? 1 : -1;
  return [...groups.values()].sort(
    (a, b) =>
      Number(a.value === null) - Number(b.value === null) ||
      descending(sign * (a.value || 0), sign * (b.value || 0)) ||
      (a.label < b.label ? -1 : a.label > b.label ? 1 : 0)
  );
}

export function describeModes(xMode: string, yMode: string): string {
  if (xMode === yMode) return modeLabel(xMode);
  return `${modeLabel(xMode)} vs ${modeLabel(yMode)}`;
}
