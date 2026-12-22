// Stat trends: turn a player's per-match rows into chartable time series.
//
// A faithful port of the bot's trends.py (the parity test in parity.test.ts
// proves both return the same numbers). Pure computation, no DOM and no
// dependencies. The rows are the dicts of `DatabaseManager._trend_row`: the
// lightweight scoreboard line every mode has, plus the round-analysis columns
// for matches whose full details were processed.
//
// Two rules shape everything in this module:
//
// - Ratios are computed from summed counts, never by averaging percentages.
//   A day of three deathmatches is sum(headshots) / sum(shots), so a 4-kill
//   warm-up game can't swing the day the way a mean of per-game percentages
//   would.
// - A stat is simply absent where its inputs are. Deathmatch is not played in
//   rounds and Riot publishes no hit breakdown for it, so ADR/ACS/KAST and
//   headshot % produce no points there rather than a misleading zero.

import { pyFormat, pyRound } from './round';
import { localDay, parseStartedAt, weekdayOf, weekStart } from './time';

// ---------------------------------------------------------------------------
// Rows
// ---------------------------------------------------------------------------

/**
 * One match of one player, as exported by the bot. Every field may be missing
 * or null: null means "not measured" and is never a zero.
 */
export interface Row {
  puuid?: string | null;
  match_id?: string | null;
  mode?: string | null;
  map?: string | null;
  agent?: string | null;
  /** ISO-8601 start time, UTC. */
  started_at?: string | null;
  kills?: number | null;
  deaths?: number | null;
  assists?: number | null;
  score?: number | null;
  headshots?: number | null;
  bodyshots?: number | null;
  legshots?: number | null;
  damage_made?: number | null;
  damage_received?: number | null;
  /** 1 won, 0 lost, null undecided (a draw, or a mode with no result). */
  won?: number | null;
  rounds_played?: number | null;
  team?: string | null;
  /** 1 when the round-analysis columns below are current and valid. */
  has_rich?: number | null;
  kast_rounds?: number | null;
  first_bloods?: number | null;
  first_deaths?: number | null;
  rounds_survived?: number | null;
  multikills_2k?: number | null;
  multikills_3k?: number | null;
  multikills_4k?: number | null;
  multikills_5k?: number | null;
  pistol_rounds_won?: number | null;
  pistol_rounds_played?: number | null;
  /** 1 when the game and its whole preceding 2 hours have practice history. */
  practice_covered?: number | null;
  analysis_version?: number | null;
  analysis_valid?: boolean | null;
  observed_rounds?: number | null;
  /** 1 when the attack/defense columns below were inferred for this match. */
  has_sides?: number | null;
  atk_rounds?: number | null;
  atk_wins?: number | null;
  atk_kills?: number | null;
  atk_deaths?: number | null;
  def_rounds?: number | null;
  def_wins?: number | null;
  def_kills?: number | null;
  def_deaths?: number | null;
}

/** A row stamped by {@link filterRows} with its start time in the player's zone. */
export interface TimedRow extends Row {
  /** Start time as UTC epoch milliseconds. All ordering uses this instant. */
  _t: number;
  /** Local calendar day, 'YYYY-MM-DD'. */
  _day: string;
  /** Local weekday, 0 = Monday to 6 = Sunday. */
  _weekday: number;
  /** Zero-based position in the play session (see insights.annotateSessionPositions). */
  _session_pos?: number | null;
}

// ---------------------------------------------------------------------------
// Modes
// ---------------------------------------------------------------------------

/** Canonical mode key -> display name. Order is the order shown in the UI. */
export const MODES: Readonly<Record<string, string>> = {
  competitive: 'Competitive',
  deathmatch: 'Deathmatch',
  teamdeathmatch: 'Team Deathmatch',
  unrated: 'Unrated',
  swiftplay: 'Swiftplay',
  spikerush: 'Spike Rush'
};

/**
 * Modes played as a series of rounds. Only these have a meaningful round
 * count: deathmatch has none, and team deathmatch's team "scores" are kill
 * totals.
 */
export const ROUND_MODES: ReadonlySet<string> = new Set([
  'competitive', 'unrated', 'swiftplay', 'spikerush', 'premier', 'replication', 'newmap', 'custom'
]);

/** Aim-practice modes, where Riot's data is thinnest. */
export const NO_ROUND_PRACTICE_MODES: ReadonlySet<string> = new Set(['deathmatch', 'teamdeathmatch']);

/** The practice loop this feature exists for: aim training modes next to ranked. */
export const DEFAULT_MODES: readonly string[] = ['competitive', 'deathmatch', 'teamdeathmatch'];

// Henrik reports modes under several spellings depending on the endpoint:
// display names ("Team Deathmatch"), queue ids ("hurm") and filter values
// ("teamdeathmatch"). Everything is folded onto the canonical keys above.
const MODE_ALIASES: Readonly<Record<string, string>> = {
  hurm: 'teamdeathmatch',
  tdm: 'teamdeathmatch',
  standard: 'unrated',
  ggteam: 'escalation',
  onefa: 'replication',
  snowball: 'snowballfight'
};

/** Canonical lowercase mode key for any Henrik mode spelling. */
export function normalizeMode(value: unknown): string | null {
  if (!value || typeof value !== 'string') return null;
  const key = [...value.toLowerCase()].filter((ch) => /[\p{L}\p{N}]/u.test(ch)).join('');
  if (!key) return null;
  return Object.hasOwn(MODE_ALIASES, key) ? MODE_ALIASES[key] : key;
}

/** Python's `str.title()`: each run of letters starts uppercase, the rest lowercase. */
function title(text: string): string {
  let previousCased = false;
  let result = '';
  for (const ch of text) {
    const cased = ch.toLowerCase() !== ch.toUpperCase();
    result += cased ? (previousCased ? ch.toLowerCase() : ch.toUpperCase()) : ch;
    previousCased = cased;
  }
  return result;
}

export function modeLabel(mode: string): string {
  return Object.hasOwn(MODES, mode) ? MODES[mode] : title(mode);
}

// ---------------------------------------------------------------------------
// Stats
// ---------------------------------------------------------------------------

/** Summed raw counts for a bucket of matches. */
export interface Totals {
  games: number;
  kills: number;
  deaths: number;
  assists: number;
  score: number;
  headshots: number;
  bodyshots: number;
  legshots: number;
  damage_made: number;
  damage_received: number;
  rounds: number;
  round_games: number;
  round_score: number;
  round_kills: number;
  round_assists: number;
  round_damage_made: number;
  round_damage_received: number;
  decided: number;
  wins: number;
  rich_games: number;
  rich_rounds: number;
  kast_rounds: number;
  first_bloods: number;
  first_deaths: number;
  rounds_survived: number;
  multikills_2k: number;
  multikills_3k: number;
  multikills_4k: number;
  multikills_5k: number;
  pistol_rounds_won: number;
  pistol_rounds_played: number;
  atk_rounds: number;
  atk_wins: number;
  atk_kills: number;
  atk_deaths: number;
  def_rounds: number;
  def_wins: number;
  def_kills: number;
  def_deaths: number;
}

export function emptyTotals(): Totals {
  return {
    games: 0, kills: 0, deaths: 0, assists: 0, score: 0, headshots: 0, bodyshots: 0,
    legshots: 0, damage_made: 0, damage_received: 0, rounds: 0, round_games: 0,
    round_score: 0, round_kills: 0, round_assists: 0, round_damage_made: 0,
    round_damage_received: 0,
    decided: 0, wins: 0, rich_games: 0, rich_rounds: 0, kast_rounds: 0, first_bloods: 0,
    first_deaths: 0, rounds_survived: 0, multikills_2k: 0, multikills_3k: 0, multikills_4k: 0,
    multikills_5k: 0, pistol_rounds_won: 0, pistol_rounds_played: 0, atk_rounds: 0,
    atk_wins: 0, atk_kills: 0, atk_deaths: 0, def_rounds: 0, def_wins: 0, def_kills: 0,
    def_deaths: 0
  };
}

// Columns summed from every row.
const LIGHT_FIELDS = [
  'kills', 'deaths', 'assists', 'score', 'headshots', 'bodyshots', 'legshots',
  'damage_made', 'damage_received'
] as const;
// Round-analysis columns, present only for matches with processed full details.
const RICH_FIELDS = [
  'kast_rounds', 'first_bloods', 'first_deaths', 'rounds_survived',
  'multikills_2k', 'multikills_3k', 'multikills_4k', 'multikills_5k'
] as const;
// Attack/defense split, present only for matches analysed with side tracking.
const SIDE_FIELDS = [
  'atk_rounds', 'atk_wins', 'atk_kills', 'atk_deaths',
  'def_rounds', 'def_wins', 'def_kills', 'def_deaths'
] as const;

/**
 * Sum the raw counts of `rows` into one {@link Totals}.
 *
 * Denominators are tracked separately per data source so a bucket mixing
 * matches with and without round analysis still divides like by like:
 * `rounds` counts rounds of every round-based match, `rich_rounds` only
 * those of matches that carry the round-analysis columns.
 */
export function accumulate(rows: readonly Row[]): Totals {
  const t = emptyTotals();
  for (const row of rows) {
    t.games += 1;
    for (const field of LIGHT_FIELDS) t[field] += row[field] || 0;
    const rounds = row.rounds_played || 0;
    if (rounds > 0) {
      t.rounds += rounds;
      t.round_games += 1;
      // Damage/score only count toward per-round stats when the match
      // has a round count to divide by.
      t.round_score += row.score || 0;
      t.round_kills += row.kills || 0;
      t.round_assists += row.assists || 0;
      t.round_damage_made += row.damage_made || 0;
      t.round_damage_received += row.damage_received || 0;
    }
    if (row.won != null) {
      t.decided += 1;
      t.wins += row.won ? 1 : 0;
    }
    if (row.has_rich && rounds > 0) {
      t.rich_games += 1;
      t.rich_rounds += rounds;
      for (const field of RICH_FIELDS) t[field] += row[field] || 0;
      t.pistol_rounds_won += row.pistol_rounds_won || 0;
      t.pistol_rounds_played += row.pistol_rounds_played || 0;
      if (row.has_sides) {
        for (const field of SIDE_FIELDS) t[field] += row[field] || 0;
      }
    }
  }
  return t;
}

function ratio(num: number, den: number, scale = 1): number | null {
  return den ? (num / den) * scale : null;
}

function shots(t: Totals): number {
  return t.headshots + t.bodyshots + t.legshots;
}

export type StatKey =
  | 'hs' | 'kd' | 'kda' | 'kills' | 'acs' | 'adr' | 'dd' | 'kpr' | 'apr' | 'win' | 'kast'
  | 'fbd' | 'fdr' | 'surv' | 'atk' | 'def' | 'atkkd' | 'defkd' | 'pistol' | 'mk2' | 'mk';

export interface Stat {
  key: StatKey;
  label: string;
  description: string;
  compute: (totals: Totals) => number | null;
  /** Suffix when formatting ('%' or ''). */
  unit: string;
  decimals: number;
  higher_is_better: boolean;
  /** The value itself is a +/- differential. */
  signed: boolean;
}

function stat(
  key: StatKey,
  label: string,
  description: string,
  compute: (totals: Totals) => number | null,
  options: Partial<Pick<Stat, 'unit' | 'decimals' | 'higher_is_better' | 'signed'>> = {}
): Stat {
  return {
    key, label, description, compute,
    unit: '', decimals: 1, higher_is_better: true, signed: false, ...options
  };
}

const STAT_LIST: readonly Stat[] = [
  stat('hs', 'Headshot %', 'Share of your hits that were headshots',
    (t) => ratio(t.headshots, shots(t), 100), { unit: '%' }),
  stat('kd', 'K/D', 'Kills per death',
    (t) => ratio(t.kills, t.deaths), { decimals: 2 }),
  stat('kda', 'KDA', 'Kills + assists per death',
    (t) => ratio(t.kills + t.assists, t.deaths), { decimals: 2 }),
  stat('kills', 'Kills per game', 'Average kills per match',
    (t) => ratio(t.kills, t.games)),
  stat('acs', 'ACS', 'Average combat score per round',
    (t) => ratio(t.round_score, t.rounds), { decimals: 0 }),
  stat('adr', 'ADR', 'Average damage per round',
    (t) => ratio(t.round_damage_made, t.rounds), { decimals: 0 }),
  stat('dd', 'Damage delta', 'Damage dealt minus damage taken, per round',
    (t) => ratio(t.round_damage_made - t.round_damage_received, t.rounds),
    { decimals: 0, signed: true }),
  stat('kpr', 'Kills per round', 'Kills per round played',
    (t) => ratio(t.round_kills, t.rounds), { decimals: 2 }),
  stat('apr', 'Assists per round', 'Assists per round played',
    (t) => ratio(t.round_assists, t.rounds), { decimals: 2 }),
  stat('win', 'Win rate', 'Share of matches won',
    (t) => ratio(t.wins, t.decided, 100), { unit: '%', decimals: 0 }),
  stat('kast', 'KAST', 'Rounds with a kill, assist, survival or trade',
    (t) => ratio(t.kast_rounds, t.rich_rounds, 100), { unit: '%', decimals: 0 }),
  stat('fbd', 'First blood diff', 'First kills minus first deaths, per game',
    (t) => ratio(t.first_bloods - t.first_deaths, t.rich_games),
    { decimals: 2, signed: true }),
  stat('fdr', 'First death %', 'Share of rounds you were the first to die in (lower is better)',
    (t) => ratio(t.first_deaths, t.rich_rounds, 100),
    { unit: '%', higher_is_better: false }),
  stat('surv', 'Survival %', 'Share of rounds you were alive at the end',
    (t) => ratio(t.rounds_survived, t.rich_rounds, 100), { unit: '%', decimals: 0 }),
  stat('atk', 'Attack round win %', 'Share of attacking rounds your team won',
    (t) => ratio(t.atk_wins, t.atk_rounds, 100), { unit: '%', decimals: 0 }),
  stat('def', 'Defense round win %', 'Share of defending rounds your team won',
    (t) => ratio(t.def_wins, t.def_rounds, 100), { unit: '%', decimals: 0 }),
  stat('atkkd', 'Attack K/D', 'Kills per death on attacking rounds',
    (t) => ratio(t.atk_kills, t.atk_deaths), { decimals: 2 }),
  stat('defkd', 'Defense K/D', 'Kills per death on defending rounds',
    (t) => ratio(t.def_kills, t.def_deaths), { decimals: 2 }),
  stat('pistol', 'Pistol round win %', 'Share of pistol rounds your team won',
    (t) => ratio(t.pistol_rounds_won, t.pistol_rounds_played, 100),
    { unit: '%', decimals: 0 }),
  // Each multikills_* column counts rounds with exactly that many kills
  // (5k: five or more), so the four never overlap.
  stat('mk2', '2+ kill rounds %', 'Share of rounds with two or more kills',
    (t) => ratio(t.multikills_2k + t.multikills_3k + t.multikills_4k + t.multikills_5k,
      t.rich_rounds, 100), { unit: '%' }),
  stat('mk', 'Multikills per game', 'Rounds with 3+ kills, per game',
    (t) => ratio(t.multikills_3k + t.multikills_4k + t.multikills_5k, t.rich_games),
    { decimals: 2 })
];

/** The stat registry, in display order. Add a stat by adding one entry above. */
export const STATS = Object.fromEntries(STAT_LIST.map((s) => [s.key, s])) as Readonly<
  Record<StatKey, Stat>
>;

/** Every stat key, in registry order. */
export const STAT_KEYS: readonly StatKey[] = STAT_LIST.map((s) => s.key);

export const DEFAULT_STAT: StatKey = 'hs';

// Totals keys whose presence shows a game actually carries a stat's inputs.
// A game can carry inputs without having a defined single-game value: a
// deathless game's K/D is undefined, but its kills still belong in every
// pooled ratio. Series, windows and eligible-game counts use this test,
// while a per-game value stays null where the quotient is undefined.
const STAT_PRESENCE: Readonly<Record<StatKey, readonly (keyof Totals)[]>> = {
  hs: ['headshots', 'bodyshots', 'legshots'],
  kd: ['kills', 'deaths'],
  kda: ['kills', 'assists', 'deaths'],
  kills: ['games'],
  acs: ['rounds'],
  adr: ['rounds'],
  dd: ['rounds'],
  kpr: ['rounds'],
  apr: ['rounds'],
  win: ['decided'],
  kast: ['rich_rounds'],
  fbd: ['rich_games'],
  fdr: ['rich_rounds'],
  surv: ['rich_rounds'],
  atk: ['atk_rounds'],
  def: ['def_rounds'],
  atkkd: ['atk_kills', 'atk_deaths'],
  defkd: ['def_kills', 'def_deaths'],
  pistol: ['pistol_rounds_played'],
  mk2: ['rich_rounds'],
  mk: ['rich_games']
};

/** Whether `totals` (usually one game's) carry `statKey`'s inputs. */
export function totalsContribute(statKey: StatKey, totals: Totals): boolean {
  let present = 0;
  for (const key of STAT_PRESENCE[statKey]) present += totals[key];
  return present > 0;
}

/** Whether one match row's counts belong in `statKey` pools and counts. */
export function rowContributes(statKey: StatKey, row: Row): boolean {
  return totalsContribute(statKey, accumulate([row]));
}

/**
 * Stats computed from round-by-round analysis of the full match payload. They
 * only exist for matches the bot has fetched and processed in full.
 */
export const RICH_STATS: ReadonlySet<StatKey> = new Set<StatKey>([
  'kast', 'fbd', 'fdr', 'surv', 'mk2', 'mk', 'atk', 'def', 'atkkd', 'defkd', 'pistol'
]);
/** ...of which these also need the attack/defense split. */
export const SIDE_STATS: ReadonlySet<StatKey> = new Set<StatKey>(['atk', 'def', 'atkkd', 'defkd']);

export const ANALYSIS_VERSION = 3;

/** Whether a round-based match still lacks (some of) its round analysis. */
export function needsAnalysis(row: Row): boolean {
  if (!row.rounds_played) return false;
  const version = row.analysis_version === undefined ? 0 : row.analysis_version;
  return version !== ANALYSIS_VERSION || !row.analysis_valid;
}

/**
 * Human formatting of a stat value, or of a change in it (`delta`).
 *
 * A change in a percentage is given in points ("+1.7 pts"): "+1.7%" would
 * read as a relative change.
 */
export function formatValue(stat: Stat, value: number | null, delta = false): string {
  if (value === null) return '-';
  const signed = stat.signed || delta;
  const unit = delta ? (stat.unit === '%' ? ' pts' : '') : stat.unit;
  // Avoid "-0.0" / "+0.0" style noise from rounding
  let rounded = pyRound(value, stat.decimals);
  if (rounded === 0) rounded = 0;
  return `${pyFormat(rounded, stat.decimals, signed)}${unit}`;
}

// ---------------------------------------------------------------------------
// Ranges and granularity
// ---------------------------------------------------------------------------

export const GRANULARITIES: Readonly<Record<string, string>> = {
  game: 'Per game',
  day: 'Daily',
  week: 'Weekly'
};
export const DEFAULT_GRANULARITY = 'game';

/** Range key -> [button label, days or null for everything]. */
export const RANGES: Readonly<Record<string, readonly [string, number | null]>> = {
  '14d': ['2 weeks', 14],
  '30d': ['30 days', 30],
  '90d': ['90 days', 90],
  all: ['All time', null]
};
export const DEFAULT_RANGE = '30d';

/** Games in the moving average drawn over the per-game view. */
export const ROLLING_WINDOW = 10;
/** Games on each side of the "recent vs before" comparison. */
export const COMPARE_WINDOW = 20;
/** Below this many games per side the comparison is noise, so it's omitted. */
export const MIN_COMPARE_GAMES = 5;

const DAY_MS = 86_400_000;

/**
 * Rows in the selected modes and time range, oldest first.
 *
 * Each returned row is a copy stamped with `_t` (its start as UTC epoch ms),
 * `_day` and `_weekday` (its local calendar day and weekday in `timeZone`:
 * day and week buckets follow the player's calendar, not UTC's). The cutoff
 * is an absolute duration before `nowMs`, and ordering is by instant.
 */
export function filterRows(
  rows: readonly Row[],
  modes: Iterable<string>,
  rangeKey: string,
  nowMs: number,
  timeZone = 'UTC'
): TimedRow[] {
  const range = Object.hasOwn(RANGES, rangeKey) ? RANGES[rangeKey] : RANGES[DEFAULT_RANGE];
  const days = range[1];
  const cutoff = days ? nowMs - days * DAY_MS : null;
  const wanted = new Set(modes);
  const kept: TimedRow[] = [];
  for (const row of rows) {
    if (row.mode == null || !wanted.has(row.mode)) continue;
    const t = parseStartedAt(row.started_at);
    if (t === null) continue;
    if (cutoff === null || t >= cutoff) {
      const day = localDay(t, timeZone);
      kept.push({ ...row, _t: t, _day: day, _weekday: weekdayOf(day) });
    }
  }
  // Array.prototype.sort is stable, so rows starting at the same instant
  // keep their input order, as with Python's sort.
  kept.sort((a, b) => a._t - b._t);
  return kept;
}

/**
 * The local calendar day (or Monday) a row falls in, as 'YYYY-MM-DD'.
 *
 * Keyed on the local date, never on the instant with its time zeroed: a week
 * spanning a daylight saving change would otherwise split into two buckets
 * an hour apart.
 */
function bucketStart(row: TimedRow, granularity: string): string {
  return granularity === 'week' ? weekStart(row._day) : row._day;
}

export interface Point {
  /** Game index (number) or bucket start ('YYYY-MM-DD' local day or Monday). */
  x: number | string;
  /** The plotted value. */
  value: number;
  /** Matches behind this point. */
  games: number;
  /** Per-game view: that single game's own value. */
  raw: number | null;
}

export interface Series {
  mode: string;
  label: string;
  points: Point[];
  /** Matches in range for this mode. */
  games: number;
  /** ...of which had the inputs for the stat. */
  games_with_data: number;
  /** Stat over the whole range. */
  overall: number | null;
  /** Stat over the latest window. */
  recent: number | null;
  /** Stat over the window before that. */
  previous: number | null;
  /** Games per comparison window (0 = none). */
  window: number;
  /** recent - previous, or null without a comparison. */
  delta: number | null;
}

/**
 * One {@link Series} per selected mode from already-filtered rows.
 *
 * `rows` must come from {@link filterRows} (oldest first, stamped).
 * Modes with no matches in range are omitted; a mode whose matches lack the
 * stat's inputs is returned with no points so the caller can say why.
 *
 * In the per-game view the x position is the match's index among *all*
 * selected-mode matches in range, so the modes interleave in true play order
 * while staying evenly spaced (no dead air between sessions).
 */
export function buildSeries(
  rows: readonly TimedRow[],
  statKey: StatKey,
  modes: readonly string[],
  granularity: string
): Series[] {
  const stat = STATS[statKey];
  const gameIndex = new Map<TimedRow, number>();
  rows.forEach((row, i) => gameIndex.set(row, i + 1));

  const result: Series[] = [];
  for (const mode of modes) {
    const modeRows = rows.filter((r) => r.mode === mode);
    if (!modeRows.length) continue;
    // Contributing games feed every pool below even when their own
    // single-game value is undefined (a deathless game's K/D), so their
    // kills are never dropped from buckets, windows or the overall value.
    // The per-game `raw` for such a game stays null.
    const usable: TimedRow[] = [];
    const rawValues: (number | null)[] = [];
    for (const row of modeRows) {
      const totals = accumulate([row]);
      if (totalsContribute(statKey, totals)) {
        usable.push(row);
        rawValues.push(stat.compute(totals));
      }
    }

    const points: Point[] = [];
    if (granularity === 'game') {
      usable.forEach((row, i) => {
        const window = usable.slice(Math.max(0, i - ROLLING_WINDOW + 1), i + 1);
        const smooth = stat.compute(accumulate(window));
        if (smooth !== null) {
          points.push({
            x: gameIndex.get(row) as number, value: smooth, games: window.length,
            raw: rawValues[i]
          });
        }
      });
    } else {
      const buckets = new Map<string, TimedRow[]>();
      for (const row of usable) {
        const start = bucketStart(row, granularity);
        const bucket = buckets.get(start);
        if (bucket) bucket.push(row);
        else buckets.set(start, [row]);
      }
      // 'YYYY-MM-DD' strings sort in date order.
      for (const start of [...buckets.keys()].sort()) {
        const bucket = buckets.get(start) as TimedRow[];
        const value = stat.compute(accumulate(bucket));
        if (value !== null) points.push({ x: start, value, games: bucket.length, raw: null });
      }
    }

    let window = Math.min(COMPARE_WINDOW, Math.floor(usable.length / 2));
    let recent: number | null = null;
    let previous: number | null = null;
    if (window >= MIN_COMPARE_GAMES) {
      recent = stat.compute(accumulate(usable.slice(-window)));
      previous = stat.compute(accumulate(usable.slice(-2 * window, -window)));
      if (recent === null || previous === null) {
        // A window can still pool to no finite ratio (every game in
        // it deathless); that is no comparison, not a flat one.
        recent = previous = null;
        window = 0;
      }
    } else {
      window = 0;
    }

    result.push({
      mode,
      label: modeLabel(mode),
      points,
      games: modeRows.length,
      games_with_data: usable.length,
      overall: usable.length ? stat.compute(accumulate(usable)) : null,
      recent,
      previous,
      window,
      delta: recent === null || previous === null ? null : recent - previous
    });
  }
  return result;
}

/** Arrow for a change, or '' when it rounds to nothing at display precision. */
export function trendArrow(stat: Stat, delta: number | null): string {
  if (delta === null || pyRound(delta, stat.decimals) === 0) return '';
  return delta > 0 ? '▲' : '▼';
}

/** Whether a change is good news; null when there is no visible change. */
export function isImprovement(stat: Stat, delta: number | null): boolean | null {
  if (delta === null || !trendArrow(stat, delta)) return null;
  return delta > 0 === stat.higher_is_better;
}
