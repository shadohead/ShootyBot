// Golden parity: the TypeScript stats port must return the same numbers as
// the bot's Python.
//
// site/parity/generate.py runs every ported Python function over fixture
// data and writes the answers to ./golden. This test replays each case on the
// TypeScript port and compares the results. After changing the Python maths,
// regenerate with `python3 site/parity/generate.py` (pytest fails until you
// do), then make this test pass again.

import { existsSync, readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

import * as formations from './formations';
import type { FormationFact, FormationOptions } from './formations';
import * as insights from './insights';
import { PyRandom } from './pyrandom';
import { pyFormat, pyRound } from './round';
import * as stack from './stack';
import { localDay, parseStartedAt, weekdayOf, weekStart } from './time';
import * as trends from './trends';
import type { Row, Series, StatKey, TimedRow } from './trends';

type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
// Case arguments are free-form JSON written by generate.py.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Args = Record<string, any>;
interface Case {
  fn: string;
  args: Args;
  result: Json;
}
type FixtureRow = Row & { _rid: number };
type FixtureFact = FormationFact & { _fid: number };

const MODULES = ['helpers', 'trends', 'insights', 'stack', 'formations'] as const;

function load(name: string): Args {
  const url = new URL(`./golden/${name}.json`, import.meta.url);
  if (!existsSync(url)) {
    throw new Error(`golden file ${name}.json is missing: run python3 site/parity/generate.py`);
  }
  const content = JSON.parse(readFileSync(url, 'utf-8')) as Args;
  if (name !== 'data' && !(Array.isArray(content.cases) && content.cases.length)) {
    throw new Error(`golden file ${name}.json holds no cases`);
  }
  return content;
}

// ---------------------------------------------------------------------------
// Fixture data
// ---------------------------------------------------------------------------

const data = load('data');
const NOW = parseStartedAt(data.now) as number;
const MODE_ORDER = Object.keys(trends.MODES);

/** A stored column list back into an object; trailing nulls were left out. */
function unpack(fields: string[], values: Json[]): Record<string, Json> {
  return Object.fromEntries(fields.map((field, i) => [field, values[i] ?? null]));
}

const ROWS: FixtureRow[] = (data.rows as Json[][]).map(
  (values, rid) => ({ ...unpack(data.row_fields, values), _rid: rid }) as FixtureRow
);
const FACTS: FixtureFact[] = (data.facts as Json[][]).map(
  (values, fid) => ({ ...unpack(data.fact_fields, values), _fid: fid }) as unknown as FixtureFact
);
if (!ROWS.length || !FACTS.length) throw new Error('golden data.json holds no fixtures');

function named<T>(table: Record<string, T> | undefined, name: string, kind: string): T {
  if (!table || !Object.hasOwn(table, name)) throw new Error(`unknown ${kind} "${name}"`);
  return table[name];
}

function dataset(name: string): FixtureRow[] {
  return named<number[]>(data.datasets, name, 'dataset').map((rid) => ROWS[rid]);
}

function factSet(name: string): FixtureFact[] {
  return named<number[]>(data.fact_sets, name, 'fact set').map((fid) => FACTS[fid]);
}

/** The rows a case's `rows` argument names (mirrors generate.py resolve_rows). */
function resolveRows(spec: Args): TimedRow[] {
  if (spec.rids) return (spec.rids as number[]).map((rid) => ROWS[rid]) as unknown as TimedRow[];
  const rows = dataset(spec.ds);
  if (spec.raw) return rows as unknown as TimedRow[];
  const tz: string = spec.tz ?? 'US/Pacific';
  const range: string = spec.range ?? 'all';
  let out = trends.filterRows(rows, spec.modes ?? MODE_ORDER, range, NOW, tz);
  if (spec.prep === 'warmup') {
    // insight_view: keep the practice lookback while targets stay in range.
    const practice = trends.filterRows(
      rows, insights.WARMUP_MODES, range, NOW - insights.WARMUP_WINDOW, tz
    );
    out = [...out.filter((r) => !insights.WARMUP_MODES.has(r.mode as string)), ...practice];
  } else if (spec.prep === 'session') {
    // insight_view: positions come from the full history in every mode.
    const full = trends.filterRows(rows, MODE_ORDER, 'all', NOW, tz);
    insights.annotateSessionPositions(full);
    const key = (r: TimedRow): string => `${r.match_id}|${r.puuid}|${r._t}`;
    const positions = new Map(full.map((r) => [key(r), r._session_pos]));
    for (const row of out) {
      const position = positions.get(key(row));
      if (position != null) row._session_pos = position;
    }
  }
  if (spec.mode) out = out.filter((r) => r.mode === spec.mode);
  return out;
}

/** `rows_by_member` for a stack: each member's filtered rows, in stack order. */
function resolveMembers(spec: Args): Map<string, TimedRow[]> {
  const members = named<[string, string[]][]>(data.stacks, spec.stack, 'stack');
  return new Map(
    members.map(([member, names]) => [
      member,
      trends.filterRows(
        names.flatMap((name) => dataset(name)), MODE_ORDER, spec.range ?? 'all', NOW,
        spec.tz ?? 'US/Pacific'
      )
    ])
  );
}

function resolveStack(spec: Args): stack.StackData {
  return stack.buildStackData(resolveMembers(spec));
}

/** Arguments spell the values JSON cannot carry as strings. */
function number(value: number | string | null): number | null {
  return typeof value === 'string' ? Number(value) : value;
}

// ---------------------------------------------------------------------------
// Running a case on the TypeScript port
// ---------------------------------------------------------------------------

function sorted(values: Iterable<string>): string[] {
  return [...values].sort();
}

function constants(module: string): unknown {
  switch (module) {
    case 'trends':
      return {
        MODES: Object.entries(trends.MODES),
        ROUND_MODES: sorted(trends.ROUND_MODES),
        NO_ROUND_PRACTICE_MODES: sorted(trends.NO_ROUND_PRACTICE_MODES),
        DEFAULT_MODES: trends.DEFAULT_MODES,
        STATS: Object.values(trends.STATS).map((s) => [
          s.key, s.label, s.description, s.unit, s.decimals, s.higher_is_better, s.signed
        ]),
        DEFAULT_STAT: trends.DEFAULT_STAT,
        RICH_STATS: sorted(trends.RICH_STATS),
        SIDE_STATS: sorted(trends.SIDE_STATS),
        ANALYSIS_VERSION: trends.ANALYSIS_VERSION,
        GRANULARITIES: Object.entries(trends.GRANULARITIES),
        DEFAULT_GRANULARITY: trends.DEFAULT_GRANULARITY,
        RANGES: Object.entries(trends.RANGES).map(([key, [label, days]]) => [key, label, days]),
        DEFAULT_RANGE: trends.DEFAULT_RANGE,
        ROLLING_WINDOW: trends.ROLLING_WINDOW,
        COMPARE_WINDOW: trends.COMPARE_WINDOW,
        MIN_COMPARE_GAMES: trends.MIN_COMPARE_GAMES
      };
    case 'insights':
      return {
        FACTOR_STATS: insights.FACTOR_STATS,
        MIN_GROUP_GAMES: insights.MIN_GROUP_GAMES,
        MIN_LEVEL_GAMES: insights.MIN_LEVEL_GAMES,
        MIN_PER_LEVEL_GAMES: insights.MIN_PER_LEVEL_GAMES,
        MIN_POINTS: insights.MIN_POINTS,
        MIN_WARMUP_GAMES: insights.MIN_WARMUP_GAMES,
        WARMUP_WINDOW_MS: insights.WARMUP_WINDOW,
        WARMUP_MODES: sorted(insights.WARMUP_MODES),
        SESSION_GAP_MS: insights.SESSION_GAP,
        WARMUP_STATS: insights.WARMUP_STATS,
        DIMENSIONS: Object.entries(insights.DIMENSIONS)
      };
    case 'stack':
      return { MIN_GROUP_GAMES: stack.MIN_GROUP_GAMES, MIN_MAP_GAMES: stack.MIN_MAP_GAMES };
    case 'formations':
      return {
        RULES_VERSION: formations.RULES_VERSION,
        MIN_SETUP_ROUNDS: formations.MIN_SETUP_ROUNDS,
        MIN_GAMES: formations.MIN_GAMES,
        MIN_COVERAGE: formations.MIN_COVERAGE,
        MIN_LURK_ROUNDS: formations.MIN_LURK_ROUNDS,
        MIN_OTHER_ROUNDS: formations.MIN_OTHER_ROUNDS,
        BOOTSTRAP_SAMPLES: formations.BOOTSTRAP_SAMPLES,
        SITES: formations.SITES,
        STACKED: formations.STACKED,
        TOGETHER: formations.TOGETHER,
        LURK: formations.LURK,
        APART: formations.APART,
        SPLITS: formations.SPLITS,
        SPREAD: formations.SPREAD,
        SHAPES: Object.entries(formations.SHAPES)
      };
    default:
      throw new Error(`unknown constants module "${module}"`);
  }
}

function perStat<T>(value: (key: StatKey) => T): Record<string, T> {
  return Object.fromEntries(trends.STAT_KEYS.map((key) => [key, value(key)]));
}

function series(a: Args): Series[] {
  return trends.buildSeries(resolveRows(a.rows), a.stat, a.modes, a.granularity);
}

/** What the trend card prints for a series, without the markdown. */
function seriesDisplay(a: Args): unknown {
  const stat = trends.STATS[a.stat as StatKey];
  return series(a).map((s) => [
    trends.formatValue(stat, s.overall), trends.formatValue(stat, s.recent),
    trends.formatValue(stat, s.previous), trends.formatValue(stat, s.delta, true),
    trends.trendArrow(stat, s.delta), trends.isImprovement(stat, s.delta)
  ]);
}

function draws(seed: number, count: number, draw: (rng: PyRandom) => number): number[] {
  const rng = new PyRandom(seed);
  return Array.from({ length: count }, () => draw(rng));
}

function formationCall(a: Args): [Map<string, TimedRow[]>, FixtureFact[], string, FormationOptions] {
  // The cards pass the stack's kept rows: an account linked to two members
  // is already left out.
  const options: FormationOptions = {
    geometryHash: a.geometry_hash, allPresent: a.all_present, mapFilter: a.map_filter
  };
  if (a.rules_version) options.rulesVersion = a.rules_version;
  return [resolveStack(a.stack).rows_by_member, factSet(a.facts), a.mode, options];
}

/** Setup and lurk cases leave out the scope's groups and facts (see generate.py). */
function withoutScope<T extends formations.FormationScope>(result: T): Omit<T, 'groups' | 'facts'> {
  const { groups: _groups, facts: _facts, ...rest } = result;
  return rest;
}

const RUNNERS: Record<string, (a: Args) => unknown> = {
  // helpers
  py_round: (a) => a.values.map((v: number) => pyRound(v, a.decimals)),
  py_format: (a) =>
    a.values.map((v: number | string) => pyFormat(number(v) as number, a.decimals, a.sign)),
  randbelow: (a) => draws(a.seed, a.count, (rng) => rng.randbelow(a.n)),
  getrandbits: (a) => draws(a.seed, a.count, (rng) => rng.getrandbits(a.k)),
  randbelow_each: (a) => {
    const rng = new PyRandom(a.seed);
    return a.bounds.map((n: number) => rng.randbelow(n));
  },
  parse_started_at: (a) => a.values.map((v: unknown) => parseStartedAt(v)),
  local_calendar: (a) =>
    a.zones.map((zone: string) =>
      a.instants.map((instant: string) => {
        const day = localDay(parseStartedAt(instant) as number, zone);
        return [day, weekdayOf(day), weekStart(day)];
      })
    ),

  // trends
  constants: (a) => constants(a.module),
  normalize_mode: (a) => a.values.map((v: unknown) => trends.normalizeMode(v)),
  mode_label: (a) => a.values.map((v: string) => trends.modeLabel(v)),
  accumulate: (a) => trends.accumulate(resolveRows(a.rows)),
  stat_values: (a) => {
    const totals = trends.accumulate(resolveRows(a.rows));
    return perStat((key) => trends.STATS[key].compute(totals));
  },
  totals_contribute: (a) => {
    const totals = trends.accumulate(resolveRows(a.rows));
    return perStat((key) => trends.totalsContribute(key, totals));
  },
  row_contributes: (a) =>
    a.rids.map((rid: number) =>
      trends.STAT_KEYS.map((key) => trends.rowContributes(key, ROWS[rid]))
    ),
  needs_analysis: (a) => resolveRows(a.rows).map((row) => trends.needsAnalysis(row)),
  format_value: (a) =>
    a.values.map((v: number | string | null) =>
      trends.formatValue(trends.STATS[a.stat as StatKey], number(v), a.delta)
    ),
  trend_arrow: (a) =>
    a.values.map((v: number | string | null) =>
      trends.trendArrow(trends.STATS[a.stat as StatKey], number(v))
    ),
  is_improvement: (a) =>
    a.values.map((v: number | string | null) =>
      trends.isImprovement(trends.STATS[a.stat as StatKey], number(v))
    ),
  filter_rows: (a) => resolveRows(a.rows),
  build_series: series,
  series_display: seriesDisplay,

  // insights
  game_value: (a) =>
    a.rids.map((rid: number) =>
      trends.STAT_KEYS.map((key) => insights.gameValue(trends.STATS[key], ROWS[rid]))
    ),
  pooled: (a) => {
    const rows = resolveRows(a.rows);
    return perStat((key) => insights.pooled(trends.STATS[key], rows));
  },
  win_factors: (a) =>
    a.stats ? insights.winFactors(resolveRows(a.rows), a.stats) : insights.winFactors(resolveRows(a.rows)),
  directions_disagree: (a) =>
    a.effects.map((effect: number | string) =>
      a.gaps.map((gap: number) =>
        insights.directionsDisagree(number(effect) as number, gap, trends.STATS[a.stat as StatKey])
      )
    ),
  effect_label: (a) =>
    a.values.map((v: number | string) => insights.effectLabel(number(v) as number)),
  correlation_label: (a) => a.values.map((v: number | null) => insights.correlationLabel(v)),
  win_rate_by_level: (a) => insights.winRateByLevel(resolveRows(a.rows), a.stat),
  pearson: (a) => insights.pearson(a.points),
  relationship: (a) =>
    insights.relationship(resolveRows(a.rows), a.x_stat, a.x_mode, a.y_stat, a.y_mode),
  warmup_effect: (a) => insights.warmupEffect(resolveRows(a.rows), a.mode),
  session_positions: (a) => {
    const rows = resolveRows(a.rows);
    insights.annotateSessionPositions(rows);
    return rows.map((row) => row._session_pos);
  },
  breakdown: (a) => insights.breakdown(resolveRows(a.rows), a.dimension, a.stat),
  describe_modes: (a) => a.pairs.map(([x, y]: [string, string]) => insights.describeModes(x, y)),

  // stack
  size_label: (a) => a.sizes.map((size: number) => stack.sizeLabel(size)),
  same_team: (a) => a.rows.map((x: Row) => a.rows.map((y: Row) => stack.sameTeam(x, y))),
  group_match_entries: (a) =>
    stack.groupMatchEntries(
      named<[string, number][]>(data.entries, a.entries, 'entries').map(
        ([member, rid]): stack.MatchEntry => [member, ROWS[rid] as unknown as TimedRow]
      )
    ),
  overlapping_puuids: (a) => stack.overlappingPuuids(resolveMembers(a.stack)),
  build_stack_data: (a) => resolveStack(a.stack),
  games_in_mode: (a) => stack.gamesInMode(resolveStack(a.stack), a.mode).map((g) => g.match_id),
  win_rate_by_size: (a) => stack.winRateBySize(resolveStack(a.stack), a.mode),
  own_win_rate: (a) => {
    const stackData = resolveStack(a.stack);
    return stackData.member_ids.map((member) => [
      member, stack.ownWinRate(stackData, member, a.mode)
    ]);
  },
  pair_synergy: (a) => stack.pairSynergy(resolveStack(a.stack), a.mode),
  compare_with_without: (a) => stack.compareWithWithout(resolveStack(a.stack), a.mode, a.stat),
  impact_samples: (a) => stack.impactSamples(resolveStack(a.stack), a.mode, a.stat),
  member_impact: (a) => stack.memberImpact(resolveStack(a.stack), a.mode, a.stat),
  stack_win_rate_by_map: (a) => stack.stackWinRateByMap(resolveStack(a.stack), a.mode),
  member_trends: (a) => stack.memberTrends(resolveStack(a.stack), a.mode, a.stat),

  // formations
  map_key: (a) => a.values.map((v: unknown) => formations.mapKey(v)),
  shape_of: (a) => factSet(a.facts).map((f) => formations.shapeOf(f)),
  site_split: (a) => factSet(a.facts).map((f) => formations.siteSplit(f)),
  summary: (a) => formations.summarizeFacts(factSet(a.facts)),
  interval: (a) => formations.bootstrapInterval(factSet(a.facts)),
  formation_scope: (a) => formations.formationScope(...formationCall(a)),
  setup_formations: (a) => withoutScope(formations.setupFormations(...formationCall(a))),
  lurk_formations: (a) => withoutScope(formations.lurkFormations(...formationCall(a)))
};

// ---------------------------------------------------------------------------
// Comparing with the golden result
// ---------------------------------------------------------------------------

const RELATIVE_TOLERANCE = 1e-9;
// Python 3.12 sums floats with compensation and the port (like the bot's
// Python 3.9) does not, so a value that should be exactly zero may come out
// as a few 1e-17: below this, a difference is no difference.
const ABSOLUTE_TOLERANCE = 1e-12;

/** UTC epoch milliseconds as generate.py's `iso()` writes an instant. */
function isoMicros(ms: number): string {
  const micros = Math.round(ms * 1000);
  const whole = Math.floor(micros / 1000);
  const fraction = String(micros - whole * 1000).padStart(3, '0');
  return `${new Date(whole).toISOString().slice(0, -1)}${fraction}Z`;
}

function isObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value) && !(value instanceof Map);
}

function show(value: unknown): string {
  if (value instanceof Map) return `Map(${JSON.stringify([...value.keys()])})`;
  // JSON has no infinities: without this an infinite effect would print as null.
  const plain = (_key: string, item: unknown) =>
    typeof item === 'number' && !Number.isFinite(item) ? String(item) : item;
  const text = JSON.stringify(value, plain) ?? String(value);
  return text.length > 120 ? `${text.slice(0, 120)}...` : text;
}

function refs(actual: unknown, id: '_rid' | '_fid'): unknown {
  return Array.isArray(actual) ? actual.map((item) => (isObject(item) ? item[id] : item)) : actual;
}

/**
 * The first difference between a golden result and the port's, or null.
 *
 * Integers, strings, booleans and nulls must be identical, floats equal
 * within the tolerance, and every object must hold exactly the golden keys:
 * a missing field or an unexpected extra one is a difference. A Map must
 * also hold its keys in the golden order.
 */
function difference(golden: Json, actual: unknown, path: string): string | null {
  const fail = (): string => `${path}: expected ${show(golden)}, got ${show(actual)}`;
  if (golden === null || typeof golden === 'boolean') return actual === golden ? null : fail();
  if (typeof golden === 'string') {
    if (typeof actual === 'number') {
      // Infinities and NaN are spelled as strings in JSON.
      return String(actual) === golden ? null : fail();
    }
    return actual === golden ? null : fail();
  }
  if (typeof golden === 'number') {
    if (typeof actual !== 'number' || Number.isNaN(actual)) return fail();
    if (Number.isInteger(golden) && Number.isInteger(actual)) return actual === golden ? null : fail();
    const allowed =
      RELATIVE_TOLERANCE * Math.max(Math.abs(golden), Math.abs(actual)) + ABSOLUTE_TOLERANCE;
    return Math.abs(actual - golden) <= allowed ? null : fail();
  }
  if (Array.isArray(golden)) {
    if (!Array.isArray(actual) || actual.length !== golden.length) return fail();
    for (let i = 0; i < golden.length; i++) {
      const found = difference(golden[i], actual[i], `${path}[${i}]`);
      if (found) return found;
    }
    return null;
  }
  // Markers written by generate.py's encode().
  if ('$dt' in golden) {
    return typeof actual === 'number' && isoMicros(actual) === golden.$dt ? null : fail();
  }
  if ('$row' in golden) return isObject(actual) && actual._rid === golden.$row ? null : fail();
  if ('$fact' in golden) return isObject(actual) && actual._fid === golden.$fact ? null : fail();
  if ('$facts' in golden) return difference(golden.$facts, refs(actual, '_fid'), `${path}.$facts`);
  if ('$rows' in golden) {
    const found = difference(golden.$rows, refs(actual, '_rid'), `${path}.$rows`);
    if (found || !('_t' in golden)) return found;
    // filter_rows cases also carry the stamps the port derives.
    const rows = actual as TimedRow[];
    return (
      difference(golden._t, rows.map((r) => isoMicros(r._t)), `${path}._t`) ??
      difference(golden._day, rows.map((r) => r._day), `${path}._day`) ??
      difference(golden._weekday, rows.map((r) => r._weekday), `${path}._weekday`)
    );
  }
  if ('$table' in golden) {
    const names = golden.$table as string[];
    const rows = golden.rows as Json[][];
    if (!Array.isArray(actual) || actual.length !== rows.length) return fail();
    for (let i = 0; i < rows.length; i++) {
      const expected = Object.fromEntries(names.map((name, j) => [name, rows[i][j]]));
      const found = difference(expected, actual[i], `${path}[${i}]`);
      if (found) return found;
    }
    return null;
  }
  const keys = Object.keys(golden);
  if (actual instanceof Map) {
    const actualKeys = [...actual.keys()];
    if (actualKeys.length !== keys.length || actualKeys.some((key, i) => key !== keys[i])) {
      return `${path}: expected keys ${show(keys)} in order, got ${show(actualKeys)}`;
    }
    for (const key of keys) {
      const found = difference(golden[key], actual.get(key), `${path}.${key}`);
      if (found) return found;
    }
    return null;
  }
  if (!isObject(actual)) return fail();
  const actualKeys = Object.keys(actual);
  const missing = keys.filter((key) => !Object.hasOwn(actual, key));
  const extra = actualKeys.filter((key) => !Object.hasOwn(golden, key));
  if (missing.length || extra.length) {
    return `${path}: missing fields ${show(missing)}, unexpected fields ${show(extra)}`;
  }
  for (const key of keys) {
    const found = difference(golden[key], actual[key], `${path}.${key}`);
    if (found) return found;
  }
  return null;
}

// ---------------------------------------------------------------------------
// The tests
// ---------------------------------------------------------------------------

const used = new Set<string>();

for (const module of MODULES) {
  const cases = load(module).cases as Case[];
  const byFunction = new Map<string, Case[]>();
  for (const item of cases) {
    const group = byFunction.get(item.fn);
    if (group) group.push(item);
    else byFunction.set(item.fn, [item]);
  }

  describe(`${module} matches Python`, () => {
    for (const [fn, group] of byFunction) {
      it(`${fn} (${group.length} cases)`, () => {
        const run = Object.hasOwn(RUNNERS, fn) ? RUNNERS[fn] : null;
        if (!run) throw new Error(`golden case names an unknown function "${fn}"`);
        used.add(fn);
        const failures: string[] = [];
        for (const item of group) {
          const found = difference(item.result, run(item.args), fn);
          if (found) failures.push(`${JSON.stringify(item.args)}\n    ${found}`);
        }
        expect(failures.slice(0, 5), `${failures.length} of ${group.length} cases differ`).toEqual([]);
      });
    }
  });
}

describe('golden coverage', () => {
  it('has cases for every ported function', () => {
    expect(Object.keys(RUNNERS).filter((fn) => !used.has(fn))).toEqual([]);
  });
});

describe('the comparison itself', () => {
  it('accepts equal values within the float tolerance', () => {
    expect(difference({ a: [1, 0.1 + 0.2, 'x', null] }, { a: [1, 0.3, 'x', null] }, 'r')).toBeNull();
    expect(difference('Infinity', Infinity, 'r')).toBeNull();
    expect(difference({ b: 1, a: 2 }, new Map([['b', 1], ['a', 2]]), 'r')).toBeNull();
  });

  it('rejects wrong, missing and unexpected values', () => {
    expect(difference(1, 2, 'r')).not.toBeNull();
    expect(difference(5, 5.000001, 'r')).not.toBeNull();
    expect(difference(62.5, 62.50001, 'r')).not.toBeNull();
    expect(difference(null, undefined, 'r')).not.toBeNull();
    expect(difference(null, 0, 'r')).not.toBeNull();
    expect(difference(0, null, 'r')).not.toBeNull();
    expect(difference(true, 1, 'r')).not.toBeNull();
    expect(difference('Infinity', -Infinity, 'r')).not.toBeNull();
    expect(difference({ a: 1, b: 2 }, { a: 1 }, 'r')).toMatch(/missing fields \["b"\]/);
    expect(difference({ a: 1 }, { a: 1, b: 2 }, 'r')).toMatch(/unexpected fields \["b"\]/);
    expect(difference([1, 2], [1, 2, 3], 'r')).not.toBeNull();
    expect(difference({ a: 1, b: 2 }, new Map([['b', 2], ['a', 1]]), 'r')).toMatch(/in order/);
    expect(difference({ $table: ['x', 'y'], rows: [[1, 2]] }, [{ x: 1 }], 'r')).not.toBeNull();
    expect(difference({ $rows: [3] }, [{ _rid: 4 }], 'r')).not.toBeNull();
  });
});
