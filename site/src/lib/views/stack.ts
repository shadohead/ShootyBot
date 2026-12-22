// The stacks page: one function per view of the bot's /shootystack card,
// returning what to say and what to draw. The findings, thresholds and
// honesty rules follow stack_view.py and stack_chart.py: insufficient,
// unavailable, flat and changed stay four different answers, ties are called
// ties, limited data is drawn gray, and nothing is named best or worst below
// the MIN_* thresholds. Written in the third person, because anyone in the
// squad may be reading.
import type { BarRow, Cell, Tone } from '#lib/charts/BarList.svelte';
import type { LineSeries } from '#lib/charts/LineChart.svelte';
import { memberColor, memberSlots } from '#lib/charts/palette.js';
import { list, plural } from '#lib/format.js';
import {
  FACTOR_STATS,
  MIN_COVERAGE,
  MIN_GAMES,
  MIN_GROUP_GAMES as MIN_IMPACT_GAMES,
  MIN_LURK_ROUNDS,
  MIN_MAP_GAMES,
  MIN_OTHER_ROUNDS,
  MIN_SETUP_ROUNDS,
  MIN_STACK_GROUP_GAMES as MIN_GROUP_GAMES,
  RICH_STATS,
  SIDE_STATS,
  STATS,
  STAT_KEYS,
  buildStackData,
  compareWithWithout,
  directionsDisagree,
  effectLabel,
  filterRows,
  formatValue,
  gamesInMode,
  impactSamples,
  mapKey,
  memberImpact,
  memberTrends,
  needsAnalysis,
  pairSynergy,
  pyFormat,
  pyRound,
  stackWinRateByMap,
  trendArrow,
  winRateBySize,
  type FormationFact,
  type FormationGroup,
  type FormationScope,
  type LurkFormations,
  type MemberImpact,
  type Row,
  type SetupFormations,
  type SetupRow,
  type StackData,
  type Stat,
  type StatKey,
  type TimedRow
} from '#lib/stats/index.js';
import { CAVEAT, type Finding } from './finding.js';

// ---------------------------------------------------------------------------
// The views and their controls
// ---------------------------------------------------------------------------

/** View key -> [tab label, one-line description]. */
export const VIEWS = {
  together: ['Win rate by stack size', 'Win rate solo, as a duo, and in bigger stacks.'],
  duos: ['Pair synergy', 'Which pairs win together, against the average pair.'],
  compare: ['With vs without the stack', 'One stat per member, in stack games and away from them.'],
  impact: ['Who swings the result', 'Whose stat differs most between stack wins and stack losses.'],
  maps: ['Maps', "The stack's win rate on each map."],
  trend: ['Trend with the stack', 'One stat over time for each member, in stack games only.'],
  setups: ['Team shapes', "Round win rate by the team's shape at first contact."],
  lurk: ['Possible lurks', 'Attack rounds where one member stood apart from the other four.']
} as const satisfies Record<string, readonly [string, string]>;

export type ViewKey = keyof typeof VIEWS;
export const VIEW_KEYS = Object.keys(VIEWS) as ViewKey[];
export const DEFAULT_VIEW: ViewKey = 'together';
export const DEFAULT_RANGE = '90d'; // shared games are rarer than solo ones
export const DEFAULT_MODE = 'competitive';
export const DEFAULT_STAT: StatKey = 'acs';
export const MIN_MEMBERS = 2;
/** The most players one team can field; a bigger selection never all plays together. */
export const TEAM_SIZE = 5;

export const SIDES = ['all', 'attack', 'defense'] as const;
export type Side = (typeof SIDES)[number];
export const PRESENCES = ['shared', 'all'] as const;
export type Presence = (typeof PRESENCES)[number];

const STAT_VIEWS: readonly ViewKey[] = ['compare', 'impact', 'trend'];
const FORMATION_VIEWS: readonly ViewKey[] = ['setups', 'lurk'];

export const usesStat = (view: ViewKey) => STAT_VIEWS.includes(view);
export const isFormationView = (view: ViewKey) => FORMATION_VIEWS.includes(view);

/** The stats a view offers: win rate is the outcome itself, so impact leaves it out. */
export function statsFor(view: ViewKey): readonly StatKey[] {
  return view === 'impact' ? FACTOR_STATS : STAT_KEYS;
}

/**
 * The member ids a `m` query parameter names: known members only, each once,
 * in roster order. A roster of exactly two needs no picking.
 */
export function parseMembers(value: string | null, rosterIds: readonly string[]): string[] {
  if (value === null) return rosterIds.length === MIN_MEMBERS ? [...rosterIds] : [];
  const wanted = new Set(value.split(','));
  return rosterIds.filter((id) => wanted.has(id));
}

/** 'the last 90 days' or 'all time'. */
export function spanText(range: string, rangeLabel: string): string {
  return range === 'all' ? 'all time' : `the last ${rangeLabel}`;
}

// ---------------------------------------------------------------------------
// Scope: the stack's rows and shared games
// ---------------------------------------------------------------------------

export type StackMember = { id: string; name: string; accounts: { key: string; riot_id?: string }[] };

export type StackScope = {
  /** Selected members with history, in roster order. */
  memberIds: string[];
  /** Member id -> display name. */
  names: ReadonlyMap<string, string>;
  /** Member id -> roster position (the member's colour slot). */
  /** Colour slots from {@link memberSlots}; null draws the member in context gray. */
  slots: ReadonlyMap<string, number | null>;
  mode: string;
  modeLabel: string;
  /** 'the last 90 days' or 'all time'. */
  span: string;
  data: StackData;
  /** Why a selected member contributes nothing, and accounts linked twice. */
  footer: string[];
};

export type StackSelection = {
  /** Null with fewer than two members who have saved games. */
  scope: StackScope | null;
  footer: string[];
};

export type ScopeOptions = {
  mode: string;
  modeLabel: string;
  /** Every team mode on offer; rows in other modes are left out. */
  modes: readonly string[];
  range: string;
  span: string;
  /** The export time, as UTC epoch ms. */
  now: number;
  timeZone: string;
  /** Formation views keep members without history, so "all selected present" still means all. */
  formations?: boolean;
};

/**
 * Riot accounts linked to more than one usable member. buildStackData leaves
 * such an account's games out entirely, so the page must say why a member who
 * clearly played contributes nothing.
 */
export function overlapNotes(usable: readonly StackMember[]): string[] {
  const owners = new Map<string, string[]>();
  for (const member of usable) {
    for (const key of new Set(member.accounts.map((a) => a.key))) {
      const names = owners.get(key);
      if (names) names.push(member.name);
      else owners.set(key, [member.name]);
    }
  }
  return [...owners.values()]
    .filter((names) => names.length > 1)
    .map(
      (names) =>
        `${list(names)} have the same Riot account linked, so its games are left out rather than counted for two members.`
    );
}

/** Why a member contributes nothing yet; null when they have history. */
function excludedReason(member: StackMember, rows: readonly Row[] | undefined): string | null {
  if (!member.accounts.length) return `${member.name} has no linked account.`;
  if (!rows || !rows.length) return `${member.name} has no saved games yet.`;
  return null;
}

/**
 * The selected members' rows in range, grouped into the games they shared.
 * Members without history are named in the footer and left out rather than
 * read as zeros.
 */
export function buildScope(
  roster: readonly StackMember[],
  rowsByMember: ReadonlyMap<string, readonly Row[]>,
  selected: readonly string[],
  options: ScopeOptions
): StackSelection {
  const chosen = roster.filter((m) => selected.includes(m.id));
  const usable: StackMember[] = [];
  const excluded: string[] = [];
  for (const member of chosen) {
    const reason = excludedReason(member, rowsByMember.get(member.id));
    if (reason === null) usable.push(member);
    else excluded.push(reason);
  }
  const footer = [...overlapNotes(usable), ...excluded];
  if (usable.length < MIN_MEMBERS) return { scope: null, footer };

  const teamModes = options.modes.filter((m) => m !== 'deathmatch');
  const timed = new Map<string, TimedRow[]>();
  for (const member of usable) {
    timed.set(
      member.id,
      filterRows(rowsByMember.get(member.id) ?? [], teamModes, options.range, options.now, options.timeZone)
    );
  }
  if (options.formations) {
    for (const member of chosen) if (!timed.has(member.id)) timed.set(member.id, []);
  }
  return {
    scope: {
      memberIds: usable.map((m) => m.id),
      names: new Map(roster.map((m) => [m.id, m.name])),
      slots: memberSlots(
        roster.map((m) => m.id),
        chosen.map((m) => m.id)
      ),
      mode: options.mode,
      modeLabel: options.modeLabel,
      span: options.span,
      data: buildStackData(timed),
      footer
    },
    footer
  };
}

const nameOf = (scope: StackScope, id: string) => scope.names.get(id) ?? '?';
const namesLabel = (scope: StackScope) => list(scope.memberIds.map((id) => nameOf(scope, id)));

/** Who, which mode, which range, how many games together. */
export function subtitleOf(scope: StackScope): string {
  const together = gamesInMode(scope.data, scope.mode).length;
  return `${namesLabel(scope)}, ${scope.modeLabel}, ${scope.span}, ${plural(together, 'game')} together`;
}

// ---------------------------------------------------------------------------
// Shared pieces
// ---------------------------------------------------------------------------

export type Legend = { tone: Tone; label: string }[];

/**
 * A finding plus each chart row as a sentence. `body` holds what the chart
 * alone does not say; `words` restates the rows the way the bot's card does,
 * for anyone who would rather read than scan.
 */
export type StackFinding = Finding & { words: string[] };

/** Everything BarList needs, plus the finding in words. */
export type BarView = StackFinding & {
  rows: BarRow[];
  columns: string[];
  labelHeader: string;
  valueHeader: string;
  legend: Legend;
  reference?: { value: number; label: string };
  max?: number;
  /** The chart's accessible caption. */
  caption: string;
};

const WIN = STATS.win;
const TRY = 'Try a longer range or another mode.';
const NO_EFFECT = 0.2;
const BIG_EFFECT = 0.8;
/** A change smaller than this share of its reference keeps its number but no verdict. */
const NOTABLE_CHANGE = 0.05;

/** Python's `f"{x:.0f}%"`. */
const pct = (value: number) => `${pyFormat(value, 0)}%`;
/** Python's `f"{x:.0%}"`. */
const share = (value: number) => `${pyFormat(value * 100, 0)}%`;
/** Keep a short run of numbers on one line, so a row's small print wraps between facts, not inside one. */
const unbroken = (text: string) => text.replaceAll(' ', '\u00a0');

function noBars(caption: string): Omit<BarView, keyof Finding> {
  return { words: [], rows: [], columns: [], labelHeader: '', valueHeader: '', legend: [], caption };
}

/**
 * A signed change against `reference`: green or red with an arrow only when
 * notable, a smaller change keeps its signed number uncoloured, and one that
 * rounds to nothing reads "Same" (insight_chart.delta_cell).
 */
export function deltaCell(stat: Stat, delta: number | null, reference: number | null): Cell {
  if (delta === null) return { text: '-', tone: 'muted' };
  if (pyRound(delta, stat.decimals) === 0) return { text: 'Same', tone: 'muted' };
  const text = formatValue(stat, delta, true);
  const scale = reference ? Math.abs(reference) : 0;
  if (scale && Math.abs(delta) < scale * NOTABLE_CHANGE) return text;
  const better = delta > 0 === stat.higher_is_better;
  return { text: `${delta > 0 ? '▲' : '▼'} ${text}`, tone: better ? 'good' : 'bad' };
}

/** A below-threshold change kept visible but verdict-free: gray, signed, no arrow. */
export function mutedDeltaCell(stat: Stat, delta: number | null): Cell {
  if (delta === null) return { text: '-', tone: 'muted' };
  if (pyRound(delta, stat.decimals) === 0) return { text: 'Same', tone: 'muted' };
  return { text: formatValue(stat, delta, true), tone: 'muted' };
}

/** A bracketed signed change for body text: "(▲ +5 pts)" or "(same)". */
function deltaText(stat: Stat, delta: number | null): string {
  if (delta === null || pyRound(delta, stat.decimals) === 0) return '(same)';
  return `(${delta > 0 ? '▲' : '▼'} ${formatValue(stat, delta, true)})`;
}

/**
 * The colour key for a chart whose gray rows are limited data. A key appears
 * only when both colours are on the chart; an all-gray chart explains itself
 * in a note instead.
 */
function limitedKey(
  tones: readonly Tone[],
  enough: string,
  limited: string
): { legend: Legend; notes: string[] } {
  const gray = tones.includes('context');
  if (!gray) return { legend: [], notes: [] };
  if (tones.includes('measure')) {
    return {
      legend: [
        { tone: 'measure', label: enough },
        { tone: 'context', label: limited }
      ],
      notes: []
    };
  }
  return { legend: [], notes: [`Every bar is gray: ${limited.charAt(0).toLowerCase()}${limited.slice(1)}.`] };
}

/** Games still lacking the round analysis the stat depends on, each counted once. */
export function pendingGames(scope: StackScope, statKey: StatKey): number {
  if (!RICH_STATS.has(statKey)) return 0;
  const side = SIDE_STATS.has(statKey);
  const pending = new Set<string>();
  for (const id of scope.memberIds) {
    for (const row of scope.data.rows_by_member.get(id) ?? []) {
      if (row.mode !== scope.mode || !row.match_id) continue;
      if (side ? needsAnalysis(row) : !row.has_rich && row.rounds_played) pending.add(row.match_id);
    }
  }
  return pending.size;
}

function pendingNote(count: number): string[] {
  return count
    ? [
        `${plural(count, 'game')} here ${count === 1 ? 'has' : 'have'} no round analysis yet, so KAST, ` +
          'attack and defense and the other round stats leave them out. A batch is analysed with every update.'
      ]
    : [];
}

// ---------------------------------------------------------------------------
// Win rate by stack size
// ---------------------------------------------------------------------------

const SIZE_PHRASES: Readonly<Record<number, string>> = {
  1: 'playing solo',
  2: 'as a duo',
  3: 'as a trio',
  4: 'as a 4-stack',
  5: 'as a 5-stack'
};

export function togetherView(scope: StackScope): BarView {
  const label = scope.modeLabel;
  const subtitle = subtitleOf(scope);
  const caption = `Win rate by stack size for ${namesLabel(scope)} in ${label}`;
  const groups = winRateBySize(scope.data, scope.mode);
  if (!groups.length) {
    return {
      ...noBars(caption),
      title: `No decided ${label} games for this stack`,
      subtitle,
      body: [],
      notes: scope.footer,
      empty: `None of these players has a decided ${label} game in ${scope.span}. ${TRY}`
    };
  }

  const games = groups.reduce((n, g) => n + g.games, 0);
  const wins = groups.reduce((n, g) => n + g.wins, 0);
  const overall = games ? (wins / games) * 100 : null;
  const rate = (g: (typeof groups)[number]) => g.win_rate as number;
  const solid = groups.filter((g) => g.games >= MIN_GROUP_GAMES);
  let title: string;
  if (solid.length >= 2) {
    const rates = solid.map(rate);
    const lo = Math.min(...rates);
    const hi = Math.max(...rates);
    if (hi - lo < 10) {
      const spread = pct(lo) === pct(hi) ? pct(hi) : `${pct(lo)} to ${pct(hi)}`;
      title = `This stack's win rate barely changes with stack size: ${spread}`;
    } else {
      const best = solid.filter((g) => pyRound(rate(g), 0) === pyRound(hi, 0));
      title =
        best.length > 1
          ? `${best.length} stack sizes share this stack's best win rate: ${pct(hi)}`
          : `This stack wins most often ${SIZE_PHRASES[best[0].size]}: ${pct(hi)} over ${plural(best[0].games, 'game')}`;
    }
  } else {
    title = 'Too few games at most stack sizes to call yet';
  }

  const words = groups.map((g) => `${g.label}: ${pct(rate(g))} over ${plural(g.games, 'game')}`);
  const notes = ["Solo pools each member's games with no other stack member."];
  if (solid.length < groups.length) notes.push(`Best size skips groups with under ${MIN_GROUP_GAMES} games.`);

  const rows = groups.map((g): BarRow => ({
    key: `size-${g.size}`,
    label: g.label,
    value: rate(g),
    display: pct(rate(g)),
    tone: g.games < MIN_GROUP_GAMES ? 'context' : 'measure',
    cols: [String(g.games)]
  }));
  const key = limitedKey(
    rows.map((r) => r.tone as Tone),
    `${MIN_GROUP_GAMES} or more games`,
    `Under ${MIN_GROUP_GAMES} games: too few to trust`
  );
  return {
    title,
    subtitle,
    body: [],
    words,
    notes: [...notes, ...key.notes, ...scope.footer, CAVEAT],
    rows,
    columns: ['Games'],
    labelHeader: 'Stack size',
    valueHeader: 'Win rate',
    legend: key.legend,
    reference: overall === null ? undefined : { value: overall, label: `Overall ${pct(overall)}` },
    max: 100,
    caption
  };
}

// ---------------------------------------------------------------------------
// Pair synergy
// ---------------------------------------------------------------------------

export function duosView(scope: StackScope): BarView {
  const label = scope.modeLabel;
  const subtitle = subtitleOf(scope);
  const caption = `Pair win rates against the average pair for ${namesLabel(scope)} in ${label}`;
  const pairs = pairSynergy(scope.data, scope.mode);
  const played = pairs.filter((p) => p.games);
  if (!played.length) {
    return {
      ...noBars(caption),
      title: `No ${label} games together for any pair in this stack`,
      subtitle,
      body: [],
      notes: scope.footer,
      empty: `No two of these players have a decided ${label} game together in ${scope.span}. ${TRY}`
    };
  }

  const rate = (p: (typeof pairs)[number]) => p.win_rate as number;
  const pairName = (p: (typeof pairs)[number]) => `${nameOf(scope, p.a)} + ${nameOf(scope, p.b)}`;
  const solid = played.filter((p) => p.games >= MIN_GROUP_GAMES);
  let title: string;
  if (pairs.length === 1 && solid.length) {
    // A duo is the only pair: there is nothing to rank it against.
    const [only] = solid;
    title = `${pairName(only)} win ${pct(rate(only))} of their games together, over ${plural(only.games, 'game')}`;
  } else if (solid.length) {
    const best = solid[0];
    const tied = solid.filter((p) => pyRound(rate(p), 0) === pyRound(rate(best), 0));
    title =
      tied.length > 1
        ? `${tied.length} pairs are tied at the top together at ${pct(rate(best))}`
        : `${pairName(best)} win the most together: ${pct(rate(best))} over ${plural(best.games, 'game')}`;
  } else {
    title = 'No pair has enough games together to rank yet';
  }

  // Below-threshold pairs are drawn on the chart but never ranked here.
  const body = solid.length ? [] : [`No pair has ${MIN_GROUP_GAMES} games together yet.`];
  const words: string[] = [];
  for (const pair of solid.slice(0, 3)) {
    let line = `${pairName(pair)}: ${pct(rate(pair))} together`;
    if (pairs.length > 1 && pair.baseline !== null && pair.delta !== null) {
      line +=
        pyRound(pair.delta, WIN.decimals) === 0
          ? ' (same as the average pair)'
          : ` (${pair.delta > 0 ? '▲' : '▼'} ${formatValue(WIN, pair.delta, true)} vs the average pair)`;
    }
    words.push(`${line} over ${plural(pair.games, 'game')}`);
  }
  const notes: string[] = [];
  // With one pair the average pair is that pair, so there is nothing to compare.
  const alone = pairs.length === 1;
  const baseline = alone ? null : played[0].baseline;
  if (baseline !== null) {
    notes.push(
      `The average pair wins ${pct(baseline)} of its ${label} games together; each pair is compared with that.`
    );
  }
  if (solid.length < played.length) {
    notes.push(`Top pairs skip pairs with under ${MIN_GROUP_GAMES} games together.`);
  }

  const rows = played.map((p): BarRow => {
    const thin = p.games < MIN_GROUP_GAMES;
    return {
      key: `${p.a}+${p.b}`,
      label: pairName(p),
      value: rate(p),
      display: pct(rate(p)),
      tone: thin ? 'context' : 'measure',
      cols: alone
        ? [String(p.games)]
        : [thin ? mutedDeltaCell(WIN, p.delta) : deltaCell(WIN, p.delta, p.baseline), String(p.games)]
    };
  });
  const key = limitedKey(
    rows.map((r) => r.tone as Tone),
    `${MIN_GROUP_GAMES} or more games`,
    `Under ${MIN_GROUP_GAMES} games: too few to trust`
  );
  return {
    title,
    subtitle,
    body,
    words,
    notes: [...notes, ...key.notes, ...scope.footer, CAVEAT],
    rows,
    columns: alone ? ['Games'] : ['Vs average', 'Games'],
    labelHeader: 'Pair',
    valueHeader: 'Win rate together',
    legend: key.legend,
    reference: baseline === null ? undefined : { value: baseline, label: `Average pair ${pct(baseline)}` },
    max: 100,
    caption
  };
}

// ---------------------------------------------------------------------------
// With the stack vs without it
// ---------------------------------------------------------------------------

export function compareView(scope: StackScope, statKey: StatKey): BarView {
  const stat = STATS[statKey];
  const label = scope.modeLabel;
  const subtitle = subtitleOf(scope);
  const caption = `Each member's ${stat.label} with the stack against without it in ${label}`;
  const pending = pendingNote(pendingGames(scope, statKey));
  const compares = compareWithWithout(scope.data, scope.mode, statKey);
  const shown = compares.filter((c) => c.with_stack !== null && c.without_stack !== null);
  if (!shown.length) {
    return {
      ...noBars(caption),
      title: `Not enough to compare ${stat.label} with and without the stack`,
      subtitle,
      body: [],
      notes: [...pending, ...scope.footer],
      empty:
        `Each member needs ${label} stack games and games away from the stack with ${stat.label} ` +
        `in ${scope.span}. ${TRY}`
    };
  }

  // Insufficient, unavailable, flat and changed are four different answers:
  // a member with one measured game a side has not been shown to be
  // unchanged, however large or small that one gap looks.
  const need = MIN_GROUP_GAMES;
  const isThin = (c: (typeof compares)[number]) => c.with_games < need || c.without_games < need;
  const eligible = shown.filter((c) => !isThin(c));
  const movers = eligible.filter((c) => pyRound(c.delta as number, stat.decimals) !== 0);
  let title: string;
  if (movers.length) {
    const biggest = movers.reduce((a, b) => (Math.abs(b.delta as number) > Math.abs(a.delta as number) ? b : a));
    title =
      `${nameOf(scope, biggest.member_id)}'s ${stat.label} ${(biggest.delta as number) > 0 ? 'rises' : 'drops'} ` +
      `most with the stack: ${formatValue(stat, biggest.with_stack)} with, ` +
      `${formatValue(stat, biggest.without_stack)} without`;
  } else if (eligible.length) {
    title = `Nobody's ${stat.label} changes much with the stack`;
  } else {
    title = `Not enough games on both sides to call ${stat.label} yet`;
  }

  const words: string[] = [];
  const notes: string[] = [];
  for (const c of compares) {
    const name = nameOf(scope, c.member_id);
    if (c.with_stack === null || c.without_stack === null) {
      const side = c.with_stack === null ? 'with' : 'without';
      notes.push(`${name} has no ${label} games ${side} the stack with ${stat.label} in this range.`);
    } else {
      const change = isThin(c) ? '(too few games to call)' : deltaText(stat, c.delta);
      words.push(
        `${name}: ${formatValue(stat, c.with_stack)} with the stack, ` +
          `${formatValue(stat, c.without_stack)} without ${change} - ` +
          `${plural(c.with_games, 'game')} with, ${c.without_games} without`
      );
    }
  }

  // Every row shares one scale: it is the same stat for everyone, so bar
  // lengths compare members as well as sides.
  const rows: BarRow[] = [];
  for (const c of shown) {
    const thin = isThin(c);
    rows.push(
      { key: `name:${c.member_id}`, label: nameOf(scope, c.member_id), heading: true, value: null, display: '' },
      {
        key: `with:${c.member_id}`,
        label: 'With the stack',
        value: c.with_stack,
        display: formatValue(stat, c.with_stack),
        tone: thin ? 'context' : 'measure',
        cols: [
          thin ? mutedDeltaCell(stat, c.delta) : deltaCell(stat, c.delta, c.without_stack),
          String(c.with_games)
        ]
      },
      {
        key: `without:${c.member_id}`,
        label: 'Without the stack',
        value: c.without_stack,
        display: formatValue(stat, c.without_stack),
        tone: 'context',
        cols: ['', String(c.without_games)]
      }
    );
  }
  const legend: Legend = [];
  if (eligible.length) {
    legend.push(
      { tone: 'measure', label: 'With the stack' },
      { tone: 'context', label: eligible.length < shown.length ? `Without the stack, or under ${need} games a side` : 'Without the stack' }
    );
  } else {
    notes.push(`Every bar is gray: no member has ${need} games on both sides, too few to compare.`);
  }
  return {
    title,
    subtitle,
    body: [],
    words,
    notes: [...notes, ...pending, ...scope.footer, CAVEAT],
    rows,
    columns: ['With vs without', 'Games'],
    labelHeader: 'Member',
    valueHeader: stat.label,
    legend,
    caption
  };
}

// ---------------------------------------------------------------------------
// Who swings the result
// ---------------------------------------------------------------------------

export function impactView(scope: StackScope, statKey: StatKey): BarView {
  const stat = STATS[statKey];
  const label = scope.modeLabel;
  const subtitle = subtitleOf(scope);
  const caption = `Each member's ${stat.label} in stack wins against losses in ${label}`;
  const pending = pendingNote(pendingGames(scope, statKey));
  const impacts = memberImpact(scope.data, scope.mode, statKey);
  const need = MIN_IMPACT_GAMES;
  if (!impacts.length) {
    // Global stack wins say nothing about per-member measured samples: one
    // analysed win and loss each is insufficient data, not a constant stat.
    const samples = [...impactSamples(scope.data, scope.mode, statKey).values()];
    if (samples.some(([wins, losses]) => wins >= need && losses >= need)) {
      return {
        ...noBars(caption),
        title: `Each member's ${stat.label} is the same in stack wins and losses`,
        subtitle,
        body: [],
        notes: [...pending, ...scope.footer],
        empty:
          `Each member's ${stat.label} is the same in stack wins and losses in these ${label} games, ` +
          'so there is nothing to separate.'
      };
    }
    const bestWins = Math.max(0, ...samples.map(([wins]) => wins));
    const bestLosses = Math.max(0, ...samples.map(([, losses]) => losses));
    return {
      ...noBars(caption),
      title: `Not enough measured ${label} stack games to compare`,
      subtitle,
      body: [],
      notes: [...pending, ...scope.footer],
      empty:
        `The most any member has is ${plural(bestWins, 'measured stack win')} and ` +
        `${plural(bestLosses, 'measured stack loss', 'measured stack losses')}, and each member needs ` +
        `${need} of each with ${stat.label}. ${TRY}`
    };
  }

  const mixed = (i: MemberImpact) => directionsDisagree(i.effect, i.gap, stat);
  const levels = (i: MemberImpact) =>
    `${formatValue(stat, i.in_wins)} in stack wins, ${formatValue(stat, i.in_losses)} in losses`;
  // As in win factors, a mixed member never headlines a direction the
  // pooled columns next to their bar contradict.
  const clear = impacts.filter((i) => !mixed(i) && Math.abs(i.effect) >= NO_EFFECT);
  let title: string;
  if (!clear.length) {
    title = `No one's ${stat.label} cleanly separates stack wins from losses`;
  } else {
    const lead = clear[0];
    const name = nameOf(scope, lead.member_id);
    title = lead.separated
      ? `${name}'s ${stat.label} completely separates stack wins from losses: ${levels(lead)}`
      : `The stack wins most when ${name}'s ${stat.label} is ${lead.effect > 0 ? 'high' : 'low'}: ${levels(lead)}`;
  }

  const anyMixed = impacts.some(mixed);
  let words = impacts.map(
    (i) => `${nameOf(scope, i.member_id)}: ${levels(i)} (${mixed(i) ? 'mixed signal' : effectLabel(i.effect)})`
  );
  const body: string[] = [];
  const notes: string[] = [];
  if (anyMixed) {
    notes.push(
      'Mixed signal: per game the stat tends one way, but pooled over every count it goes the other way, ' +
        'so no direction is claimed for it.'
    );
  }
  if (!anyMixed && impacts.every((i) => Math.abs(i.effect) < NO_EFFECT)) {
    words = [];
    body.push(`No one's ${stat.label} separates stack wins from losses clearly yet.`);
  }
  const ranked = new Set(impacts.map((i) => i.member_id));
  const missing = scope.memberIds.filter((id) => !ranked.has(id)).map((id) => nameOf(scope, id));
  if (missing.length) notes.push(`Not enough stack wins and losses yet for: ${missing.join(', ')}.`);
  notes.push(
    'A longer bar is a bigger gap between stack wins and losses, measured against how much the stat swings game to game.'
  );

  // A mixed member's pooled columns point the other way, so they get no
  // directional colour: gray, with the row labelled "(mixed)".
  const toneOf = (i: MemberImpact): Tone =>
    mixed(i) || Math.abs(i.effect) < NO_EFFECT ? 'context' : i.effect > 0 ? 'measure' : 'neg';
  const rows = impacts.map((i): BarRow => {
    const name = nameOf(scope, i.member_id);
    return {
      key: i.member_id,
      label: mixed(i) ? `${name} (mixed)` : name,
      // Complete separation has no finite effect, so it stays out of the
      // scale and is labelled in words instead of drawn as a bar.
      value: i.separated ? null : i.effect,
      display: mixed(i) ? '' : formatValue(stat, i.gap, true),
      note: i.separated ? 'Completely separates' : undefined,
      tone: toneOf(i),
      cols: [formatValue(stat, i.in_wins), formatValue(stat, i.in_losses), `${i.wins} / ${i.losses}`]
    };
  });
  const tones = new Set(impacts.map(toneOf));
  const legend: Legend =
    tones.size > 1 || !tones.has('measure')
      ? (
          [
            ['measure', 'Higher in stack wins'],
            ['neg', 'Higher in stack losses'],
            ['context', anyMixed ? 'Mixed or about the same' : 'About the same']
          ] as [Tone, string][]
        )
          .filter(([tone]) => tones.has(tone))
          .map(([tone, text]) => ({ tone, label: text }))
      : [];
  const finite = impacts.filter((i) => !i.separated).map((i) => i.effect);
  return {
    title,
    subtitle,
    body,
    words,
    notes: [...notes, ...pending, ...scope.footer, CAVEAT],
    rows,
    columns: ['In wins', 'In losses', 'Wins / losses'],
    labelHeader: 'Member',
    valueHeader: 'Gap between wins and losses',
    legend,
    // The big-gap mark keeps a small effect from filling the whole track.
    reference: finite.some((e) => e > 0) ? { value: BIG_EFFECT, label: 'A big gap starts here' } : undefined,
    max: finite.some((e) => e > 0) ? 1 : undefined,
    caption
  };
}

// ---------------------------------------------------------------------------
// Maps
// ---------------------------------------------------------------------------

export function mapsView(scope: StackScope): BarView {
  const label = scope.modeLabel;
  const subtitle = subtitleOf(scope);
  const caption = `Stack win rate by map for ${namesLabel(scope)} in ${label}`;
  const groups = stackWinRateByMap(scope.data, scope.mode);
  if (!groups.length) {
    return {
      ...noBars(caption),
      title: `No decided ${label} stack games`,
      subtitle,
      body: [],
      notes: scope.footer,
      empty: `These players have no decided ${label} game together in ${scope.span}. ${TRY}`
    };
  }

  const value = (g: (typeof groups)[number]) => g.value as number;
  const total = groups.reduce((n, g) => n + g.games, 0);
  const overall = (groups.reduce((n, g) => n + (value(g) / 100) * g.games, 0) / total) * 100;
  const solid = groups.filter((g) => g.games >= MIN_MAP_GAMES);
  const body = [`Overall: ${pct(overall)} across ${plural(total, 'stack game')}`];
  const notes: string[] = [];
  let title: string;
  if (solid.length >= 2) {
    const best = solid[0];
    const worst = solid[solid.length - 1];
    const bests = solid.filter((g) => g.value === best.value);
    const worsts = solid.filter((g) => g.value === worst.value);
    const named = (tied: typeof groups) =>
      tied.map((g) => `${g.label} ${pct(value(g))} (${plural(g.games, 'game')})`).join(', ');
    body.push(`Best: ${named(bests)}`, `Worst: ${named(worsts)}`);
    if (best.value === worst.value) {
      title = `This stack wins at the same rate on every map: ${pct(value(best))}`;
    } else if (bests.length > 1 || worsts.length > 1) {
      title = "This stack's best or worst maps are tied";
    } else {
      title =
        `This stack's best map is ${best.label} at ${pct(value(best))}, ` +
        `worst ${worst.label} at ${pct(value(worst))}`;
    }
    if (solid.length < groups.length) {
      notes.push(`Best and worst skip maps with under ${MIN_MAP_GAMES} stack games.`);
    }
  } else {
    title = 'Not enough stack games per map to rank them yet';
  }

  const rows = groups.map((g): BarRow => ({
    key: g.label,
    label: g.label,
    value: value(g),
    display: pct(value(g)),
    tone: g.games < MIN_MAP_GAMES ? 'context' : 'measure',
    cols: [String(g.games)]
  }));
  const key = limitedKey(
    rows.map((r) => r.tone as Tone),
    `${MIN_MAP_GAMES} or more games`,
    `Under ${MIN_MAP_GAMES} games: too few to trust`
  );
  return {
    title,
    subtitle,
    body,
    words: [],
    notes: [...notes, ...key.notes, ...scope.footer, CAVEAT],
    rows,
    columns: ['Games'],
    labelHeader: 'Map',
    valueHeader: 'Stack win rate',
    legend: key.legend,
    reference: { value: overall, label: `Overall ${pct(overall)}` },
    max: 100,
    caption
  };
}

// ---------------------------------------------------------------------------
// Trend with the stack
// ---------------------------------------------------------------------------

export type TrendView = StackFinding & {
  series: LineSeries[];
  /** One row per member: the whole range as a bar, then the recent window. */
  summary: { rows: BarRow[]; columns: string[] };
  /** The weekly points as a table: one row per week, one cell per member. */
  table: { members: string[]; weeks: { week: string; cells: string[] }[] };
  caption: string;
};

export function trendView(scope: StackScope, statKey: StatKey): TrendView {
  const stat = STATS[statKey];
  const label = scope.modeLabel;
  const subtitle = subtitleOf(scope);
  const caption = `Each member's weekly ${stat.label} in ${label} stack games`;
  const pending = pendingNote(pendingGames(scope, statKey));
  const trends = memberTrends(scope.data, scope.mode, statKey);
  if (!trends.length) {
    return {
      title: `No ${label} stack games with ${stat.label}`,
      subtitle,
      body: [],
      words: [],
      notes: [...pending, ...scope.footer],
      empty: `These players have no ${label} game together with ${stat.label} in ${scope.span}. ${TRY}`,
      series: [],
      summary: { rows: [], columns: [] },
      table: { members: [], weeks: [] },
      caption
    };
  }

  // Only the recent-vs-previous window (which itself needs enough games a
  // side) may call a rise or fall: two sparse weekly points may not bypass
  // that minimum, and a leader needs enough stack games too.
  const changes = trends.filter((t) => t.delta !== null && pyRound(t.delta, stat.decimals) !== 0);
  const solid = trends.filter((t) => t.games >= MIN_GROUP_GAMES && t.overall !== null);
  let title: string;
  if (changes.length) {
    const size = (t: (typeof trends)[number]) => Math.abs(t.delta as number);
    const biggest = Math.max(...changes.map(size));
    const leaders = changes.filter(
      (t) => pyRound(size(t), stat.decimals) === pyRound(biggest, stat.decimals)
    );
    if (leaders.length > 1) {
      title = `Several members' ${stat.label} moved the same with the stack`;
    } else {
      const lead = leaders[0];
      title =
        `${nameOf(scope, lead.member_id)}'s ${stat.label} is ${(lead.delta as number) > 0 ? 'rising' : 'falling'} ` +
        `most with the stack: ${formatValue(stat, lead.recent)} over the last ${lead.window} stack games, ` +
        `${formatValue(stat, lead.previous)} in the ${lead.window} before`;
    }
  } else if (trends.some((t) => t.window)) {
    title = `Nobody's ${stat.label} has moved much with the stack`;
  } else if (solid.length) {
    const sign = stat.higher_is_better ? 1 : -1;
    const best = Math.max(...solid.map((t) => sign * (t.overall as number)));
    const leaders = solid.filter(
      (t) => pyRound(sign * (t.overall as number), stat.decimals) === pyRound(best, stat.decimals)
    );
    if (leaders.length > 1) {
      title = stat.higher_is_better
        ? `Members are level at the top on ${stat.label} with the stack`
        : `Members share the lowest ${stat.label} with the stack`;
    } else {
      const lead = stat.higher_is_better ? `leads the stack on ${stat.label}` : `has the lowest ${stat.label} with the stack`;
      title =
        `${nameOf(scope, leaders[0].member_id)} ${lead}: ` +
        `${formatValue(stat, leaders[0].overall)} over ${plural(leaders[0].games, 'stack game')}`;
    }
  } else {
    title = `Not enough stack games to rank ${stat.label} yet`;
  }

  const words = trends.map((t) => {
    let line =
      `${nameOf(scope, t.member_id)}: ${formatValue(stat, t.overall)} over ${plural(t.games, 'stack game')}`;
    if (t.delta !== null) {
      const arrow = trendArrow(stat, t.delta);
      line += arrow
        ? `. ${arrow} ${formatValue(stat, t.delta, true)}: last ${t.window} stack games ` +
          `${formatValue(stat, t.recent)} vs ${formatValue(stat, t.previous)} in the ${t.window} before`
        : `. Flat: last ${t.window} stack games match the ${t.window} before (${formatValue(stat, t.recent)})`;
    }
    return line;
  });
  const notes: string[] = [];
  const charted = new Set(trends.map((t) => t.member_id));
  const missing = scope.memberIds.filter((id) => !charted.has(id)).map((id) => nameOf(scope, id));
  if (missing.length) notes.push(`No stack games with ${stat.label} yet for: ${missing.join(', ')}.`);

  // A member under the game minimum keeps their line for context, drawn
  // gray so a game or two cannot read as a standing.
  const isThin = (t: (typeof trends)[number]) => t.games < MIN_GROUP_GAMES;
  const colorOf = (t: (typeof trends)[number]) =>
    isThin(t) ? 'var(--context)' : memberColor(scope.slots.get(t.member_id));
  if (trends.some(isThin)) {
    notes.push(`Gray lines have under ${MIN_GROUP_GAMES} stack games: shown for context, too few to rank.`);
  }
  const uncoloured = trends.filter((t) => !isThin(t) && scope.slots.get(t.member_id) === null);
  if (uncoloured.length) {
    notes.push(
      `There are eight line colours, so ${list(uncoloured.map((t) => nameOf(scope, t.member_id)))} ` +
        `${uncoloured.length === 1 ? 'is' : 'are'} drawn gray; the table below names every line.`
    );
  }
  notes.push('Each point is one week of stack games, pooled from counts.');

  const series = trends.map((t): LineSeries => ({
    key: t.member_id,
    label: nameOf(scope, t.member_id),
    color: colorOf(t),
    points: t.points.map(([week, value, games]) => ({ x: Date.parse(`${week}T00:00:00Z`), y: value, n: games }))
  }));

  // The columns compare each member's last N stack games with the N before.
  // N is named in the header only when it is the same for every member (a
  // member with few games compares a shorter window).
  const windows = new Set(trends.filter((t) => t.window).map((t) => t.window));
  const window = windows.size === 1 && trends.every((t) => t.window) ? [...windows][0] : 0;
  const summary = {
    columns: [window ? `Last ${window} games` : 'Recent', window ? `Vs ${window} before` : 'Vs before', 'Stack games'],
    rows: trends.map((t): BarRow => ({
      key: t.member_id,
      label: nameOf(scope, t.member_id),
      swatch: colorOf(t),
      value: t.overall,
      display: formatValue(stat, t.overall),
      tone: isThin(t) ? 'context' : 'measure',
      cols: [
        t.recent === null ? { text: '-', tone: 'muted' } : formatValue(stat, t.recent),
        deltaCell(stat, t.delta, t.previous),
        String(t.games)
      ]
    }))
  };

  const weeks = [...new Set(trends.flatMap((t) => t.points.map(([week]) => week)))].sort();
  const table = {
    members: trends.map((t) => nameOf(scope, t.member_id)),
    weeks: weeks.map((week) => ({
      week,
      cells: trends.map((t) => {
        const point = t.points.find(([w]) => w === week);
        return point ? `${formatValue(stat, point[1])} (${point[2]})` : '-';
      })
    }))
  };
  return {
    title,
    subtitle,
    body: [],
    words,
    notes: [...notes, ...pending, ...scope.footer, CAVEAT],
    series,
    summary,
    table,
    caption
  };
}

// ---------------------------------------------------------------------------
// Team shapes and possible lurks
// ---------------------------------------------------------------------------

const SHAPE_PHRASES: Readonly<Record<string, string>> = {
  'Stacked on one site': 'stacked on one site',
  'All 5 together': 'with all 5 together',
  '4 together + possible lurk': 'with a possible lurk',
  '4 together + 1 apart': 'with 4 together and 1 apart',
  'Split 3-2': 'split 3-2',
  'Split 3-1-1': 'split 3-1-1',
  'Split 2-2-1': 'split 2-2-1',
  'Spread out': 'spread out'
};

const ASSOCIATION =
  'Association only. A possible lurk means one player stood well apart from the other four, not that ' +
  'they meant to lurk. Callout regions are approximate and the classifier is not yet validated against ' +
  'labelled matches.';

/** The maps a formation view can narrow to: those the stack's team games in this mode were on. */
export function formationMaps(scope: StackScope): { value: string; label: string }[] {
  const maps = new Map<string, string>();
  for (const id of scope.memberIds) {
    for (const row of scope.data.rows_by_member.get(id) ?? []) {
      if (row.mode === scope.mode && row.map && mapKey(row.map)) maps.set(mapKey(row.map), row.map);
    }
  }
  return [...maps.entries()]
    .map(([value, label]) => ({ value, label }))
    .sort((a, b) => a.label.localeCompare(b.label));
}

/**
 * Shared games with no position analysis under the current rules and
 * geometry: their rounds count as not classified until an update reaches them.
 */
export function unanalysedGames(
  groups: readonly FormationGroup[],
  facts: readonly FormationFact[],
  rulesVersion: string,
  geometryHash: string | null
): number {
  const analysed = new Set<string>();
  for (const fact of facts) {
    if (fact.rules_version === rulesVersion && (geometryHash === null || fact.geometry_hash === geometryHash)) {
      analysed.add(fact.match_id);
    }
  }
  return new Set(groups.filter((g) => !analysed.has(g.match_id)).map((g) => g.match_id)).size;
}

function positionsNote(count: number): string[] {
  return count
    ? [
        `${plural(count, 'game')} here ${count === 1 ? 'has' : 'have'} no position analysis yet, so ` +
          `${count === 1 ? 'its' : 'their'} rounds count as not classified. A batch is analysed with every update.`
      ]
    : [];
}

function formationScopeLines(result: FormationScope, presence: Presence): string[] {
  const who = presence === 'all' ? 'all selected members' : 'at least two selected members';
  const lines = [`All five teammates' positions, in games where ${who} played on the same team.`];
  if (result.total) {
    let line = `Classified ${result.classified}/${result.total} team-rounds (${share(result.coverage_all)}).`;
    if (result.median_seconds !== null) {
      line +=
        ` Each snapshot is the round's first kill, before any plant: median ` +
        `${pyFormat(result.median_seconds, 0)}s in, ${share(result.within_15s / result.classified)} within 15s.`;
    }
    lines.push(line);
  }
  return lines;
}

function formationFooter(result: FormationScope): string[] {
  const notes: string[] = [];
  const reasons = Object.entries(result.exclusions)
    .filter(([, count]) => count)
    .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
    .map(([reason, count]) => `${reason.replaceAll('-', ' ')}: ${count}`);
  if (reasons.length) {
    notes.push(`Not classified (a round can have several reasons): ${reasons.join(', ')}.`);
  }
  notes.push(ASSOCIATION);
  return notes;
}

const NO_FORMATION_ROWS =
  'No classified rounds for these filters yet. Try all maps, at least two selected members present, or a longer range.';

/**
 * The two highest attack win rates (else defense) that meet the evidence
 * gates, as numbers; without any, say there is not enough to compare.
 */
export function setupsTitle(rows: readonly SetupRow[]): string {
  for (const side of ['attack', 'defense'] as const) {
    const ranked = rows
      .filter((r) => r.side === side && r.sufficient)
      .sort((a, b) => (b.rate as number) - (a.rate as number));
    if (ranked.length) {
      const parts = ranked.slice(0, 2).map((r) => `${pct(r.rate as number)} ${SHAPE_PHRASES[r.label] ?? r.label}`);
      return `${side === 'attack' ? 'Attack' : 'Defense'} rounds won: ${parts.join(', ')}`;
    }
  }
  return 'Team shape at first contact: not enough rounds to compare yet';
}

export type FormationOptions = {
  presence: Presence;
  /** Shared games still waiting for position analysis. */
  pending?: number;
};

export function setupsView(
  scope: StackScope,
  result: SetupFormations,
  options: FormationOptions & { side: Side }
): BarView {
  const subtitle = subtitleOf(scope);
  const caption = `Round win rate by team shape for ${namesLabel(scope)} in ${scope.modeLabel}`;
  const rows = result.rows.filter((r) => options.side === 'all' || r.side === options.side);
  const body = formationScopeLines(result, options.presence);
  const words: string[] = [];
  const notes: string[] = [];
  const bars: BarRow[] = [];
  // A plausible range exists only above the gates, so its column does too.
  const ranged = rows.some((r) => r.interval);
  for (const side of ['attack', 'defense'] as const) {
    const sideRows = rows.filter((r) => r.side === side);
    const sideName = side === 'attack' ? 'Attack' : 'Defense';
    if (sideRows.length) {
      bars.push({ key: `side:${side}`, label: sideName, heading: true, value: null, display: '' });
    }
    for (const r of sideRows) {
      const rate = r.rate !== null ? `${pct(r.rate)} won` : 'no decided rounds';
      const interval = r.interval
        ? `, plausible range ${pyFormat(r.interval[0], 0)}-${pyFormat(r.interval[1], 0)}%`
        : '';
      const split = r.common_split ? `; most often ${listSplit(r.common_split)} (${share(r.common_share)})` : '';
      words.push(
        `${sideName}, ${r.label}: ${rate} (${r.wins}/${r.rounds} rounds, ${r.games} games${interval}), ` +
          `${share(r.share)} of ${side} rounds${split}${r.sufficient ? '' : ' - limited data'}`
      );
      bars.push({
        key: `${side}:${r.label}`,
        label: r.label,
        detail: r.common_split ? `Most often ${unbroken(`${listSplit(r.common_split)} (${share(r.common_share)})`)}` : undefined,
        value: r.rate,
        display: r.rate === null ? 'No decided rounds' : pct(r.rate),
        tone: r.sufficient ? 'measure' : 'context',
        cols: [
          `${r.wins}/${r.rounds}`,
          String(r.games),
          share(r.share),
          ...(ranged ? [r.interval ? `${pyFormat(r.interval[0], 0)}-${pyFormat(r.interval[1], 0)}%` : ''] : [])
        ]
      });
    }
  }
  if (rows.some((r) => !r.sufficient)) {
    notes.push(
      `Gray rows: under ${MIN_SETUP_ROUNDS} decided rounds or ${MIN_GAMES} games, or under ` +
        `${share(MIN_COVERAGE)} of team-rounds classified. They show counts only, never a comparison.`
    );
  }
  if (rows.length) notes.push("Share is of that side's classified rounds. This is not a recommendation.");
  if (ranged) {
    notes.push('Range is the plausible range of the round win rate, from resampling whole games. Only rows above the gates get one.');
  }
  notes.push(...formationFooter(result), ...positionsNote(options.pending ?? 0));
  const keyed = rows.some((r) => r.sufficient) && rows.some((r) => !r.sufficient);
  return {
    title: setupsTitle(rows),
    subtitle,
    body,
    words,
    notes: rows.length ? [...notes, ...scope.footer, CAVEAT] : [...notes, ...scope.footer],
    empty: rows.length ? undefined : NO_FORMATION_ROWS,
    rows: bars,
    columns: ['Rounds won', 'Games', 'Share', ...(ranged ? ['Range'] : [])],
    labelHeader: 'Shape',
    valueHeader: 'Round win rate',
    legend: keyed
      ? [
          { tone: 'measure', label: 'Enough rounds to compare' },
          { tone: 'context', label: 'Limited data: counts only' }
        ]
      : [],
    max: 100,
    caption
  };
}

/**
 * The most frequent possible lurk that meets the gates, against that
 * member's own other attack rounds.
 */
export function lurkTitle(rows: LurkFormations['rows'], names: ReadonlyMap<string, string>): string {
  const enough = rows.filter((r) => r.sufficient);
  if (!enough.length) return 'Possible lurks on attack: not enough rounds to compare yet';
  const r = enough[0];
  return (
    `Attack rounds won: ${pct(r.rate as number)} when ${names.get(r.member) ?? '?'} was the possible lurk, ` +
    `${pct(r.other.rate as number)} otherwise`
  );
}

export function lurkView(scope: StackScope, result: LurkFormations, options: FormationOptions): BarView {
  const subtitle = subtitleOf(scope);
  const caption =
    `Attack round win rate with each member as the possible lurk, ` +
    `for ${namesLabel(scope)} in ${scope.modeLabel}`;
  const rows = result.rows;
  const body = formationScopeLines(result, options.presence);
  const words: string[] = [];
  const notes: string[] = [];
  const bars: BarRow[] = [];
  const counts = (s: { wins: number; rounds: number; games: number }) =>
    `${s.wins}/${plural(s.rounds, 'round')}, ${plural(s.games, 'game')}`;
  for (const r of rows) {
    const other = r.other;
    const name = nameOf(scope, r.member);
    let line = r.observed
      ? `${name}: possible lurk in ${r.observed}/${r.attack_rounds} attack rounds (${share(r.share)})`
      : `${name}: never the possible lurk in ${r.attack_rounds} attack rounds`;
    if (r.rate !== null) {
      line += `; the team won ${pct(r.rate)} of those (${r.wins}/${r.rounds}, ${r.games} games)`;
    }
    if (other.rate !== null) {
      line +=
        r.rate === null
          ? `; the team won ${pct(other.rate)} of them`
          : `, against ${pct(other.rate)} of their other attack rounds`;
      line += ` (${other.wins}/${other.rounds}, ${other.games} games)`;
    }
    words.push(`${line}${r.sufficient ? '' : ' - limited data'}.`);

    if (r.rate === null && other.rate === null) continue;
    bars.push(
      { key: `name:${r.member}`, label: name, heading: true, value: null, display: '' },
      {
        key: `lurk:${r.member}`,
        label: 'As the possible lurk',
        detail: `${r.sufficient ? '' : 'Limited data: '}${unbroken(counts(r))}`,
        value: r.rate,
        display: r.rate === null ? (r.observed ? 'No decided rounds' : 'Never the possible lurk') : pct(r.rate),
        tone: r.sufficient ? 'measure' : 'context',
        cols: [
          r.sufficient ? deltaCell(WIN, r.delta, other.rate) : mutedDeltaCell(WIN, r.delta),
          `${share(r.share)} of ${r.attack_rounds}`
        ]
      },
      {
        key: `other:${r.member}`,
        label: 'Their other attack rounds',
        detail: unbroken(counts(other)),
        value: other.rate,
        display: other.rate === null ? 'No decided rounds' : pct(other.rate),
        tone: 'context',
        cols: ['', '']
      }
    );
  }
  if (rows.some((r) => !r.sufficient)) {
    notes.push(
      `Limited data: under ${MIN_LURK_ROUNDS} possible-lurk rounds, ${MIN_OTHER_ROUNDS} other attack rounds ` +
        `or ${MIN_GAMES} games on either side, or under ${share(MIN_COVERAGE)} of team-rounds classified. ` +
        'Those rows show counts only, never a comparison.'
    );
  }
  if (bars.length) notes.push('As the lurk: the share of their attack rounds in which they were the possible lurk.');
  notes.push(...formationFooter(result), ...positionsNote(options.pending ?? 0));
  const drawn = bars.length > 0;
  return {
    title: lurkTitle(rows, scope.names),
    subtitle,
    body,
    words,
    notes: drawn ? [...notes, ...scope.footer, CAVEAT] : [...notes, ...scope.footer],
    empty: drawn ? undefined : rows.length ? 'No decided attack rounds for these filters yet.' : NO_FORMATION_ROWS,
    rows: bars,
    columns: ['Vs other rounds', 'As the lurk'],
    labelHeader: 'Member',
    valueHeader: 'Attack rounds won',
    legend: rows.some((r) => r.sufficient)
      ? [
          { tone: 'measure', label: 'As the possible lurk' },
          { tone: 'context', label: 'Their other attack rounds, or limited data' }
        ]
      : [],
    max: 100,
    caption
  };
}

/** The maths keeps the bot's "A 2 · Mid 1" form for parity; the site lists it with commas. */
function listSplit(split: string): string {
  return split.split(' · ').join(', ');
}
