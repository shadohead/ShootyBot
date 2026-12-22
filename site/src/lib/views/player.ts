// The player page: one function per view, returning what to say and what to
// draw. The wording and thresholds follow the bot's /shootytrends and
// /shootyinsights cards (trend_view.py, insight_view.py), in the third person
// because anyone in the squad may be reading.
import type { BarRow, Tone } from '#lib/charts/BarList.svelte';
import type { LineSeries } from '#lib/charts/LineChart.svelte';
import type { MatchRow } from '#lib/data.js';
import { plural } from '#lib/format.js';
import { describe, inline, modeName } from '#lib/squad.js';
import {
  DIMENSIONS,
  FACTOR_STATS,
  GRANULARITIES,
  MIN_GROUP_GAMES,
  MIN_LEVEL_GAMES,
  MIN_PER_LEVEL_GAMES,
  MIN_POINTS,
  MIN_WARMUP_GAMES,
  NO_ROUND_PRACTICE_MODES,
  RICH_STATS,
  SESSION_GAP,
  SIDE_STATS,
  STATS,
  WARMUP_MODES,
  WARMUP_WINDOW,
  accumulate,
  annotateSessionPositions,
  breakdown,
  buildSeries,
  correlationLabel,
  effectLabel,
  filterRows,
  formatValue,
  gameValue,
  isImprovement,
  needsAnalysis,
  pooled,
  pyFormat,
  relationship,
  rowContributes,
  trendArrow,
  warmupEffect,
  winFactors,
  winRateByLevel,
  type Dimension,
  type Relationship,
  type Row,
  type Series,
  type Stat,
  type StatKey,
  type TimedRow,
  type Totals
} from '#lib/stats/index.js';
import { CAVEAT, type Finding } from './finding.js';

// ---------------------------------------------------------------------------
// Scope: the rows every view starts from
// ---------------------------------------------------------------------------

/** A match row once filterRows has stamped it; the extra counters ride along. */
export type PlayerRow = TimedRow & MatchRow;

export type Scope = {
  name: string;
  /** Every mode, inside the range, oldest first, stamped with session positions. */
  rows: PlayerRow[];
  /** As rows, but practice games reach two hours before the range (warm-up evidence). */
  warmupRows: TimedRow[];
  /** 'the last 90 days' or 'all time'. */
  span: string;
};

const SPANS: Record<string, string> = {
  '14d': 'the last 2 weeks',
  '30d': 'the last 30 days',
  '90d': 'the last 90 days',
  all: 'all time'
};

export function spanText(range: string): string {
  return SPANS[range] ?? SPANS['30d'];
}

export function buildScope(
  name: string,
  all: readonly MatchRow[],
  modes: readonly string[],
  range: string,
  now: number,
  timeZone: string
): Scope {
  const rows = filterRows(all, modes, range, now, timeZone) as PlayerRow[];
  // Session positions come from the full history in every mode, so a session
  // that began before the range keeps its positions.
  const full = filterRows(all, modes, 'all', now, timeZone);
  annotateSessionPositions(full);
  const key = (r: TimedRow) => `${r.match_id}|${r.puuid}|${r._t}`;
  const positions = new Map(full.map((r) => [key(r), r._session_pos]));
  for (const row of rows) {
    const position = positions.get(key(row));
    if (position != null) row._session_pos = position;
  }
  // Keep the practice lookback while target games stay in the range.
  const practice = filterRows(all, [...WARMUP_MODES], range, now - WARMUP_WINDOW, timeZone);
  const warmupRows = [...rows.filter((r) => !WARMUP_MODES.has(r.mode ?? '')), ...practice];
  return { name, rows, warmupRows, span: spanText(range) };
}

const ofMode = (scope: Scope, mode: string) => scope.rows.filter((r) => r.mode === mode);

/** Games still lacking the round analysis the given stats depend on. */
export function pendingGames(rows: readonly Row[], ...statKeys: StatKey[]): number {
  if (!statKeys.some((k) => RICH_STATS.has(k))) return 0;
  if (statKeys.some((k) => SIDE_STATS.has(k))) return rows.filter((r) => needsAnalysis(r)).length;
  return rows.filter((r) => !r.has_rich && r.rounds_played).length;
}

function pendingNote(count: number): string[] {
  return count
    ? [
        `${plural(count, 'game')} here ${count === 1 ? 'has' : 'have'} no round analysis yet, so KAST, ` +
          'attack and defense and the other round stats leave them out. A batch is analysed with every update.'
      ]
    : [];
}

const TRY = 'Try a longer range or another mode.';
const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);
const losses = (n: number) => plural(n, 'loss', 'losses');

// ---------------------------------------------------------------------------
// Trends
// ---------------------------------------------------------------------------

export type TrendRow = {
  mode: string;
  label: string;
  overall: string;
  games: string;
  recent: string;
  previous: string;
  change: { text: string; tone?: 'good' | 'bad' | 'muted' };
};

export type TrendView = Finding & {
  series: LineSeries[];
  xKind: 'index' | 'date';
  rows: TrendRow[];
  /** Games per comparison window, when any mode has one. */
  window: number;
};

function trendTitle(stat: Stat, series: Series[]): string {
  const lead = series.find((s) => s.delta !== null) ?? series.find((s) => s.overall !== null);
  if (!lead) return `No ${inline(stat)} data in these games`;
  const subject = `${lead.label} ${inline(stat)}`;
  if (lead.delta === null) {
    return `${subject}: ${formatValue(stat, lead.overall)} over ${plural(lead.games_with_data, 'game')}`;
  }
  if (!trendArrow(stat, lead.delta)) {
    return `${subject} is flat over the last ${lead.window} games (${formatValue(stat, lead.recent)})`;
  }
  return (
    `${subject} is ${lead.delta > 0 ? 'up' : 'down'} ${formatValue(stat, Math.abs(lead.delta), true).replace('+', '')} ` +
    `over the last ${lead.window} games: ${formatValue(stat, lead.recent)}, from ${formatValue(stat, lead.previous)}`
  );
}

export function trendView(
  scope: Scope,
  statKey: StatKey,
  modes: readonly string[],
  granularity: string,
  color: (mode: string) => string
): TrendView {
  const stat = STATS[statKey];
  const wanted = new Set(modes);
  const rows = scope.rows.filter((r) => wanted.has(r.mode ?? ''));
  const series = buildSeries(rows, statKey, modes, granularity).map((s) => ({
    ...s,
    label: modeName(s.mode)
  }));
  const wantedText = modes.map(modeName).join(', ');
  const subtitle = `${scope.name}, ${GRANULARITIES[granularity].toLowerCase()}, ${scope.span}, ${plural(rows.length, 'game')}`;
  const base = { series: [], xKind: 'index' as const, rows: [], window: 0, body: [], notes: [] };
  if (!series.length) {
    return {
      ...base,
      title: `No ${wantedText} games in ${scope.span}`,
      subtitle,
      empty: `${scope.name} has no ${wantedText} games in ${scope.span}. Try a longer range or other modes.`
    };
  }

  const notes: string[] = [];
  const missing = modes.filter((m) => !series.some((s) => s.mode === m)).map(modeName);
  if (missing.length) notes.push(`No ${missing.join(', ')} games in this range.`);
  // Riot's match data carries no hit or damage breakdown for some modes
  // (free-for-all deathmatch at least). Say so only where it really is absent.
  const blind = series
    .filter((s) => NO_ROUND_PRACTICE_MODES.has(s.mode) && s.games && !s.games_with_data)
    .map((s) => s.label);
  if (blind.length) {
    notes.push(
      `Riot does not publish the data ${inline(stat)} needs for ${blind.join(' or ')} games, ` +
        'so it cannot be charted there. K/D and kills per game work in every mode.'
    );
  }
  notes.push(...pendingNote(pendingGames(rows, statKey)));
  if (granularity === 'game') {
    notes.push('The line is a moving figure over the latest 10 games, pooled from counts. Hover for single games.');
  }

  const xKind = granularity === 'game' ? 'index' : 'date';
  const lines: LineSeries[] = series
    .filter((s) => s.points.length)
    .map((s) => ({
      key: s.mode,
      label: s.label,
      color: color(s.mode),
      points: s.points.map((p) => ({
        x: typeof p.x === 'number' ? p.x : Date.parse(`${p.x}T00:00:00Z`),
        y: p.value,
        n: p.games,
        raw: p.raw
      }))
    }));
  const table = series.map((s): TrendRow => {
    const good = isImprovement(stat, s.delta);
    return {
      mode: s.mode,
      label: s.label,
      overall: formatValue(stat, s.overall),
      games: s.games_with_data < s.games ? `${s.games_with_data} of ${s.games}` : String(s.games),
      recent: s.delta === null ? '-' : formatValue(stat, s.recent),
      previous: s.delta === null ? '-' : formatValue(stat, s.previous),
      change:
        s.delta === null
          ? { text: '-', tone: 'muted' }
          : good === null
            ? { text: 'Flat', tone: 'muted' }
            : { text: `${trendArrow(stat, s.delta)} ${formatValue(stat, s.delta, true)}`, tone: good ? 'good' : 'bad' }
    };
  });
  const window = Math.max(0, ...series.map((s) => s.window));
  return {
    title: trendTitle(stat, series),
    subtitle,
    body: [],
    notes,
    series: lines,
    xKind,
    rows: table,
    window,
    empty: lines.length ? undefined : `None of these games carry the data ${inline(stat)} needs.`
  };
}

// ---------------------------------------------------------------------------
// What separates wins from losses
// ---------------------------------------------------------------------------

export type Legend = { tone: Tone; label: string }[];
export type FactorsView = Finding & { rows: BarRow[]; legend: Legend };

const NO_EFFECT = 0.2;
const MAX_FACTORS = 12;

export function factorsView(scope: Scope, mode: string): FactorsView {
  const rows = ofMode(scope, mode);
  const label = modeName(mode);
  const wins = rows.filter((r) => r.won === 1).length;
  const lost = rows.filter((r) => r.won === 0).length;
  const notes = pendingNote(pendingGames(rows, ...FACTOR_STATS));
  const subtitle = `${scope.name}, ${label}, ${scope.span}, ${plural(wins, 'win')} and ${losses(lost)}`;
  const factors = winFactors(rows);
  if (!factors.length) {
    const need = MIN_GROUP_GAMES;
    const enough = wins >= need && lost >= need;
    return {
      title: enough
        ? `No stat was measured in enough ${label} wins and losses`
        : `Not enough ${label} results to compare wins with losses`,
      subtitle,
      body: [],
      notes,
      rows: [],
      legend: [],
      empty: enough
        ? `${label} has ${plural(wins, 'win')} and ${losses(lost)} here, but no stat was measured in at least ` +
          `${need} of each, or every stat is the same in wins and losses. ${TRY}`
        : `${plural(wins, 'win')} and ${losses(lost)} in this range, and it takes ${need} of each. ${TRY}`
    };
  }

  const body: string[] = [];
  for (const factor of factors.slice(0, 3)) {
    const stat = STATS[factor.stat];
    const size = factor.mixed ? 'mixed signal' : effectLabel(factor.effect);
    body.push(
      `${stat.label}: ${formatValue(stat, factor.in_wins)} in wins, ` +
        `${formatValue(stat, factor.in_losses)} in losses (${size}).`
    );
  }
  const anyMixed = factors.some((f) => f.mixed);
  const flat = factors.filter((f) => Math.abs(f.effect) < NO_EFFECT).map((f) => STATS[f.stat].label);
  if (flat.length && flat.length === factors.length && !anyMixed) {
    body.length = 0;
    body.push(`Nothing separates ${scope.name}'s wins from losses clearly yet.`);
  } else if (flat.length && flat.length < factors.length) {
    notes.push(`About the same win or lose: ${flat.join(', ')}.`);
  }
  if (anyMixed) {
    notes.push(
      'Mixed signal: per game the stat tends one way, but pooled over every count it goes the other way, ' +
        'so no direction is claimed for it.'
    );
  }
  notes.push('A longer bar is a bigger gap between wins and losses, measured against how much the stat swings game to game.');

  // A mixed factor must never headline a direction its own pooled columns
  // contradict, so the title comes from the first clean factor only.
  const clear = factors.filter((f) => !f.mixed && Math.abs(f.effect) >= NO_EFFECT);
  const title = !clear.length
    ? `No stat cleanly separates ${scope.name}'s wins from losses`
    : `${STATS[clear[0].stat].label} ${clear[0].separated ? 'completely separates' : 'separates'} ` +
      `${scope.name}'s wins from losses${clear[0].separated ? '' : ' the most'}`;

  const toneOf = (f: (typeof factors)[number]): Tone =>
    f.mixed || Math.abs(f.effect) < NO_EFFECT ? 'context' : f.effect > 0 ? 'measure' : 'neg';
  const shown = factors.slice(0, MAX_FACTORS);
  const bars = shown.map((f): BarRow => {
    const stat = STATS[f.stat];
    return {
      key: f.stat,
      label: stat.label,
      detail: f.mixed ? 'Mixed signal' : undefined,
      value: f.separated ? null : f.effect,
      display: f.mixed ? '' : formatValue(stat, f.gap, true),
      note: f.separated ? 'Completely separates' : undefined,
      tone: toneOf(f),
      cols: [formatValue(stat, f.in_wins), formatValue(stat, f.in_losses), `${f.wins} / ${f.losses}`]
    };
  });
  const tones = new Set(shown.map(toneOf));
  const legend: Legend =
    tones.size > 1 || !tones.has('measure')
      ? ([
          ['measure', 'Higher in wins'],
          ['neg', 'Higher in losses'],
          ['context', anyMixed ? 'Mixed or about the same' : 'About the same']
        ] as [Tone, string][])
          .filter(([tone]) => tones.has(tone))
          .map(([tone, text]) => ({ tone, label: text }))
      : [];
  return { title, subtitle, body, notes: [...notes, CAVEAT], rows: bars, legend };
}

// ---------------------------------------------------------------------------
// Win rate by level
// ---------------------------------------------------------------------------

export type LevelsView = Finding & { rows: BarRow[]; overall: number | null; legend: Legend };

// A middle level is a peak or a dip only when it stands this many points clear
// of both ends; 52% against 51.5% is the same win rate, not a turning point.
const PEAK_MARGIN = 5;

export function levelsView(scope: Scope, mode: string, statKey: StatKey): LevelsView {
  const stat = STATS[statKey];
  const name = inline(stat);
  const rows = ofMode(scope, mode);
  const label = modeName(mode);
  const notes = pendingNote(pendingGames(rows, statKey));
  const levels = winRateByLevel(rows, statKey);
  const who = `${scope.name}, ${label}, ${scope.span}`;
  if (!levels.length) {
    const have = rows.filter((r) => r.won != null && gameValue(stat, r) !== null).length;
    const enough = have >= MIN_LEVEL_GAMES;
    return {
      title: enough
        ? `${stat.label} varies too little to sort these games into levels`
        : `Not enough ${label} games with ${name}`,
      subtitle: who,
      body: [],
      notes,
      rows: [],
      overall: null,
      legend: [],
      empty: enough
        ? `${scope.name}'s ${name} is the same in too many of these ${label} games to sort them into low, middle and high.`
        : `${have} of the ${MIN_LEVEL_GAMES} decided games with ${name} that this needs. ${TRY}`
    };
  }

  const [low, middle] = levels;
  const high = levels[levels.length - 1];
  const rate = (value: number) => `${pyFormat(value, 0)}%`;
  const sizes = levels.map((l) => l.games);
  // Tie-safe levels are thirds only when their sizes nearly match; uneven
  // levels are described by their actual sizes, never as thirds.
  const thirds = Math.max(...sizes) - Math.min(...sizes) <= 1;
  const rates = levels.map((l) => l.win_rate);
  let takeaway: string;
  let title: string;
  if (Math.min(...sizes) < MIN_PER_LEVEL_GAMES) {
    takeaway = `Some levels hold too few games to call this yet (each level needs ${MIN_PER_LEVEL_GAMES}).`;
    title = `Not enough games in every ${name} level to call yet`;
  } else if (Math.max(...rates) - Math.min(...rates) < 10) {
    takeaway = `The win rate barely moves with ${name}.`;
    title = `${scope.name}'s win rate barely changes with ${name}`;
  } else if (middle.win_rate - Math.max(low.win_rate, high.win_rate) >= PEAK_MARGIN) {
    takeaway = `The win rate peaks in the middle ${name} games.`;
    title = `${scope.name}'s win rate peaks in middle ${name} games`;
  } else if (Math.min(low.win_rate, high.win_rate) - middle.win_rate >= PEAK_MARGIN) {
    takeaway = `The win rate dips in the middle ${name} games.`;
    title = `${scope.name}'s win rate dips in middle ${name} games`;
  } else if (high.win_rate >= low.win_rate) {
    takeaway = `${scope.name} wins more often in high ${name} games (${pyFormat(high.win_rate - low.win_rate, 0)} pts).`;
    title = `${scope.name} wins more often when ${name} is high`;
  } else {
    takeaway = `${scope.name} wins less often in high ${name} games (${pyFormat(low.win_rate - high.win_rate, 0)} pts).`;
    title = `${scope.name} wins less often when ${name} is high`;
  }
  const games = sizes.reduce((a, b) => a + b, 0);
  const wins = levels.reduce((a, l) => a + l.wins, 0);
  const body = [
    `Win rate from the low to the high ${name} games: ${rates.map(rate).join(', then ')}.`,
    takeaway
  ];
  notes.push(
    (thirds
      ? `Low, middle and high are thirds of ${scope.name}'s own games`
      : 'Equal values share a level, so these levels are uneven') +
      `: ${levels.map((l) => `${l.label.toLowerCase()} ${plural(l.games, 'game')}`).join(', ')}.`
  );
  const limited = levels.some((l) => l.games < MIN_PER_LEVEL_GAMES);
  const bars = levels.map((l): BarRow => ({
    key: l.label,
    label: l.label,
    detail:
      l.low === l.high
        ? formatValue(stat, l.low)
        : `${formatValue(stat, l.low)} to ${formatValue(stat, l.high)}`,
    value: l.win_rate,
    display: rate(l.win_rate),
    tone: l.games < MIN_PER_LEVEL_GAMES ? 'context' : 'measure',
    cols: [String(l.games), `${l.wins}-${l.games - l.wins}`]
  }));
  return {
    title,
    subtitle: `${who}, ${plural(games, 'game')} ${thirds ? 'split into thirds' : 'in 3 levels'}`,
    body,
    notes: [...notes, CAVEAT],
    rows: bars,
    overall: games ? (wins / games) * 100 : null,
    legend: limited
      ? [
          { tone: 'measure', label: 'Win rate' },
          { tone: 'context', label: `Under ${MIN_PER_LEVEL_GAMES} games` }
        ]
      : []
  };
}

// ---------------------------------------------------------------------------
// One stat against another
// ---------------------------------------------------------------------------

export type LinkView = Finding & {
  rel: Relationship | null;
  xLabel: string;
  yLabel: string;
  clearTrend: boolean;
};

export function linkView(
  scope: Scope,
  xMode: string,
  xStat: StatKey,
  yMode: string,
  yStat: StatKey
): LinkView {
  const sx = STATS[xStat];
  const sy = STATS[yStat];
  const sameMode = xMode === yMode;
  const xLabel = `${modeName(xMode)} ${inline(sx)}`;
  const yLabel = `${modeName(yMode)} ${inline(sy)}`;
  const blank = { rel: null, xLabel, yLabel, clearTrend: false, body: [], notes: [] };
  if (sameMode && xStat === yStat) {
    return {
      ...blank,
      title: 'Both sides are the same stat in the same mode',
      subtitle: `${scope.name}, ${scope.span}`,
      empty: 'Change one of the four selects to compare two different things.'
    };
  }
  const notes = pendingNote(
    pendingGames(ofMode(scope, xMode), xStat) + (sameMode && xStat === yStat ? 0 : pendingGames(ofMode(scope, yMode), yStat))
  );
  const rel = relationship(scope.rows, xStat, xMode, yStat, yMode);
  const count = plural(rel.points.length, rel.unit);
  const what =
    rel.unit === 'day'
      ? sameMode
        ? "each point is one day's games"
        : 'each point is a day both modes were played'
      : 'each point is a game';

  let title = `${xLabel} against ${yLabel}`;
  let verdict = `needs ${MIN_POINTS} for a verdict`;
  const body: string[] = [];
  let empty: string | undefined;
  if (rel.r === null) {
    if (rel.points.length < MIN_POINTS) {
      const text = `Only ${count} with both ${xLabel} and ${yLabel} in this range, and a link needs ${MIN_POINTS}. Here ${what}. Try a longer range.`;
      if (rel.points.length) body.push(text);
      else empty = text;
      title = `Too few ${rel.unit}s to relate ${xLabel} and ${yLabel}`;
    } else {
      body.push(`One of the two stats never changed across these ${count}, so there is nothing to relate.`);
    }
  } else {
    const strength = correlationLabel(rel.r);
    const r = pyFormat(rel.r, 2, true);
    verdict = `${strength} (r = ${r})`;
    const direction = rel.r > 0 ? 'higher' : 'lower';
    if (Math.abs(rel.r) < 0.2) {
      title = `${xLabel} says little about ${yLabel}`;
      body.push(`${capital(strength)} (r = ${r}) across ${count}.`, `${title}.`);
    } else {
      title = `When ${xLabel} is higher, ${yLabel} tends to be ${direction}`;
      body.push(
        `${capital(strength)} (r = ${r}) across ${count}.`,
        `${capital(rel.unit)}s with higher ${xLabel} tend to have ${direction} ${yLabel}.`
      );
    }
    notes.push(`Here ${what}. r runs from -1 to +1, and 0 means no link.`);
  }
  return {
    title,
    subtitle: `${scope.name}, ${scope.span}, each dot is one ${rel.unit} (${rel.points.length}), ${verdict}`,
    body,
    notes: rel.points.length ? [...notes, CAVEAT] : notes,
    empty,
    rel: rel.points.length ? rel : null,
    xLabel,
    yLabel,
    clearTrend: rel.r !== null && Math.abs(rel.r) >= 0.2
  };
}

// ---------------------------------------------------------------------------
// Warm-up
// ---------------------------------------------------------------------------

export type WarmupGroup = { stat: StatKey; label: string; rows: BarRow[] };
export type WarmupView = Finding & { groups: WarmupGroup[] };

export function warmupView(scope: Scope, mode: string): WarmupView {
  const label = modeName(mode);
  const hours = Math.floor(WARMUP_WINDOW / 3_600_000);
  const warmup = warmupEffect(scope.warmupRows, mode);
  const need = MIN_WARMUP_GAMES;
  const body = [
    `${plural(warmup.warm_games, 'game')} after a warm-up and ${warmup.cold_games} with no recorded warm-up.`
  ];
  const groups: WarmupGroup[] = [];
  let win: { warm: number; cold: number } | null = null;
  for (const metric of warmup.metrics) {
    const stat = STATS[metric.stat];
    if (metric.warm_games < need || metric.cold_games < need || metric.warm === null || metric.cold === null) {
      body.push(
        `${stat.label}: ${metric.warm_games} warm and ${metric.cold_games} no warm-up eligible games; ` +
          `it needs ${need} measured games in each group.`
      );
      continue;
    }
    if (metric.stat === 'win') win = { warm: metric.warm, cold: metric.cold };
    const delta = metric.warm - metric.cold;
    const good = isImprovement(stat, delta);
    groups.push({
      stat: metric.stat,
      label: stat.label,
      rows: [
        {
          key: 'warm',
          label: 'After a warm-up',
          value: metric.warm,
          display: formatValue(stat, metric.warm),
          tone: 'measure',
          cols: [
            String(metric.warm_games),
            good === null
              ? { text: 'Same', tone: 'muted' }
              : { text: `${trendArrow(stat, delta)} ${formatValue(stat, delta, true)}`, tone: good ? 'good' : 'bad' }
          ]
        },
        {
          key: 'cold',
          label: 'No recorded warm-up',
          value: metric.cold,
          display: formatValue(stat, metric.cold),
          tone: 'context',
          cols: [String(metric.cold_games), '']
        }
      ]
    });
  }
  // With nothing to chart and every stat short by the same counts, the
  // opening line and the empty state already say it all.
  const [first] = warmup.metrics;
  if (!groups.length && warmup.metrics.every((m) => m.warm_games === first.warm_games && m.cold_games === first.cold_games)) {
    body.length = 1;
  }
  const notes: string[] = [];
  if (warmup.unknown_games) {
    notes.push(
      `${plural(warmup.unknown_games, 'game')} left out: practice history does not cover the game and its full ` +
        `${hours}-hour lookback (before tracking began, or in a gap between updates).`
    );
  }
  notes.push(
    `Warm-up uses start-to-start timing: a deathmatch or team deathmatch started within ${hours} hours before the game. ` +
      'No recorded warm-up means neither is recorded in that window.'
  );
  if (groups.length) notes.push('Bars are scaled per stat; compare lengths only within the same stat.', CAVEAT);
  let subtitle = `${scope.name}, ${label}, ${scope.span}`;
  if (warmup.unknown_games) subtitle += `, ${warmup.unknown_games} left out for unknown practice history`;
  return {
    title: win
      ? `Observed win rate: ${pyFormat(win.warm, 0)}% after warm-up, ${pyFormat(win.cold, 0)}% without`
      : groups.length
        ? 'Observed stats with and without a recorded warm-up'
        : `Not enough measured ${label} games to compare warm-ups`,
    subtitle,
    body,
    notes,
    groups,
    empty: groups.length
      ? undefined
      : `A comparison needs ${need} measured games after a warm-up and ${need} with no recorded warm-up.`
  };
}

// ---------------------------------------------------------------------------
// Breakdown
// ---------------------------------------------------------------------------

const MIN_SPLIT_GAMES = 3;
const SPLIT_PHRASES: Record<Dimension, (label: string) => string> = {
  map: (l) => `on ${l}`,
  agent: (l) => `as ${l}`,
  session: (l) => `in the ${l} game`,
  weekday: (l) => `on ${l}`
};

export type SplitView = Finding & { rows: BarRow[]; overall: { value: number; text: string } | null; legend: Legend };

export function splitView(scope: Scope, mode: string, statKey: StatKey, dimension: Dimension): SplitView {
  const stat = STATS[statKey];
  const rows = ofMode(scope, mode);
  const label = modeName(mode);
  const notes = pendingNote(pendingGames(rows, statKey));
  const groups = breakdown(rows, dimension, statKey).filter((g) => g.value !== null);
  const who = `${scope.name}, ${label}, ${scope.span}`;
  if (!groups.length) {
    return {
      title: `No ${label} games with ${inline(stat)}`,
      subtitle: who,
      body: [],
      notes,
      rows: [],
      overall: null,
      legend: [],
      empty: `No ${label} games with ${inline(stat)} in this range. ${TRY}`
    };
  }
  const overall = pooled(stat, rows);
  // The sample behind every number here is the measured (eligible) games,
  // so that is the count the page states and thresholds on.
  const eligible = rows.filter((r) => rowContributes(statKey, r)).length;
  const body = [
    eligible < rows.length
      ? `Overall: ${formatValue(stat, overall)} across ${plural(eligible, 'game')} with ${inline(stat)} (${plural(rows.length, 'game')} in range).`
      : `Overall: ${formatValue(stat, overall)} across ${plural(rows.length, 'game')}.`
  ];
  let title = `${stat.label} by ${DIMENSIONS[dimension].toLowerCase()}`;
  const solid = groups.filter((g) => g.games >= MIN_SPLIT_GAMES);
  if (solid.length >= 2) {
    const sign = stat.higher_is_better ? 1 : -1;
    // Python's max and min keep the first of equal values.
    let best = solid[0];
    let worst = solid[0];
    for (const g of solid) {
      if (sign * (g.value as number) > sign * (best.value as number)) best = g;
      if (sign * (g.value as number) < sign * (worst.value as number)) worst = g;
    }
    body.push(
      `Best: ${best.label} ${formatValue(stat, best.value)} (${plural(best.games, 'game')}). ` +
        `Worst: ${worst.label} ${formatValue(stat, worst.value)} (${plural(worst.games, 'game')}).`
    );
    if (best.value !== worst.value) {
      const where = SPLIT_PHRASES[dimension];
      title = `${stat.label} is best ${where(best.label)}, worst ${where(worst.label)}`;
    }
  }
  const limited = solid.length < groups.length;
  if (limited) notes.push(`Best and worst skip groups with under ${MIN_SPLIT_GAMES} measured games.`);
  if (dimension === 'session') {
    notes.push(
      `A gap of ${Math.floor(SESSION_GAP / 3_600_000)} hours or more between game starts starts a new session. ` +
        `Sessions count games in every mode; this split shows ${label} games only.`
    );
  }
  const bars = groups.map((g): BarRow => ({
    key: g.label,
    label: g.label,
    value: g.value,
    display: formatValue(stat, g.value),
    tone: g.games >= MIN_SPLIT_GAMES ? 'measure' : 'context',
    cols: [String(g.games)]
  }));
  return {
    title,
    subtitle: `${who}, ${eligible < rows.length ? `${plural(eligible, 'game')} with data` : plural(rows.length, 'game')}`,
    body,
    notes: [...notes, CAVEAT],
    rows: bars,
    overall: overall === null ? null : { value: overall, text: `Overall ${formatValue(stat, overall)}` },
    legend: limited
      ? [
          { tone: 'measure', label: stat.label },
          { tone: 'context', label: `Under ${MIN_SPLIT_GAMES} games` }
        ]
      : []
  };
}

// ---------------------------------------------------------------------------
// All stats
// ---------------------------------------------------------------------------

export type CareerRow = { key: string; label: string; hint?: string; cells: string[] };
export type CareerSection = { key: string; title: string; note?: string; rows: CareerRow[] };
export type Career = {
  columns: { mode: string; label: string; games: number }[];
  sections: CareerSection[];
};

const sum = (rows: readonly MatchRow[], field: keyof MatchRow): number | null => {
  let total = 0;
  let seen = false;
  for (const row of rows) {
    const value = row[field];
    if (typeof value === 'number') {
      total += value;
      seen = true;
    }
  }
  return seen ? total : null;
};
const whole = (value: number | null) => (value === null ? '-' : value.toLocaleString('en-US'));
const per = (num: number | null, den: number | null, decimals: number) =>
  num === null || !den
    ? '-'
    : decimals
      ? pyFormat(num / den, decimals)
      : Math.round(num / den).toLocaleString('en-US');
const share = (num: number | null, den: number | null) =>
  num === null || !den ? '-' : `${pyFormat((num / den) * 100, 0)}% (${num} of ${den})`;

/** Every stat the bot knows, per mode, over the scope's range. */
export function career(rows: readonly PlayerRow[], modes: readonly string[]): Career {
  const byMode = modes.map((mode) => {
    const own = rows.filter((r) => r.mode === mode);
    // The extra counters only mean something for games with current analysis.
    const rich = own.filter((r) => r.has_rich && r.rounds_played);
    return { mode, own, rich, totals: accumulate(own) };
  });
  const row = (key: string, label: string, cell: (m: (typeof byMode)[number]) => string, hint?: string): CareerRow => ({
    key,
    label,
    hint,
    cells: byMode.map(cell)
  });
  const statRow = (key: StatKey): CareerRow =>
    row(key, STATS[key].label, (m) => formatValue(STATS[key], STATS[key].compute(m.totals)), describe(STATS[key]));
  const count = (key: string, label: string, pick: (t: Totals) => number, hint?: string) =>
    row(key, label, (m) => (m.totals.games ? whole(pick(m.totals)) : '-'), hint);
  // Round-analysis counts mean nothing where no game was analysed.
  const richCount = (key: string, label: string, pick: (t: Totals) => number) =>
    row(key, label, (m) => (m.totals.rich_games ? whole(pick(m.totals)) : '-'));
  const clutch = (index: number) =>
    row(`clutch${index}`, `1v${index + 1}`, (m) => {
      let won = 0;
      let tried = 0;
      let seen = false;
      for (const r of m.rich) {
        if (!r.clutches_attempted) continue;
        seen = true;
        tried += r.clutches_attempted[index] ?? 0;
        won += r.clutches_won?.[index] ?? 0;
      }
      return !seen ? '-' : tried ? `${won} of ${tried}` : '0';
    });
  const best = (rowsOf: readonly MatchRow[], field: keyof MatchRow, pick: (values: number[]) => number) => {
    const values = rowsOf.map((r) => r[field]).filter((v): v is number => typeof v === 'number' && v > 0);
    return values.length ? pick(values) : null;
  };

  const sections: CareerSection[] = [
    {
      key: 'results',
      title: 'Results',
      rows: [
        row('games', 'Games', (m) => whole(m.totals.games)),
        row('record', 'Record', (m) => (m.totals.decided ? `${m.totals.wins}-${m.totals.decided - m.totals.wins}` : '-'),
          'Wins and losses; draws and modes without a result are left out'),
        statRow('win')
      ]
    },
    {
      key: 'combat',
      title: 'Combat',
      rows: [
        statRow('kd'),
        statRow('kda'),
        statRow('kills'),
        statRow('kpr'),
        statRow('apr'),
        statRow('acs'),
        statRow('adr'),
        statRow('dd'),
        statRow('hs'),
        count('kills_total', 'Kills', (t) => t.kills),
        count('deaths_total', 'Deaths', (t) => t.deaths),
        count('assists_total', 'Assists', (t) => t.assists)
      ]
    },
    {
      key: 'rounds',
      title: 'Round by round',
      note: 'From games with full round analysis only; the first row says how many.',
      rows: [
        row('analysed', 'Games analysed', (m) =>
          m.totals.round_games ? `${m.totals.rich_games} of ${m.totals.round_games}` : '-'),
        statRow('kast'),
        statRow('surv'),
        statRow('fbd'),
        richCount('fb', 'First bloods', (t) => t.first_bloods),
        richCount('fd', 'First deaths', (t) => t.first_deaths),
        statRow('fdr'),
        statRow('mk2'),
        statRow('mk'),
        richCount('k2', 'Rounds with 2 kills', (t) => t.multikills_2k),
        richCount('k3', 'Rounds with 3 kills', (t) => t.multikills_3k),
        richCount('k4', 'Rounds with 4 kills', (t) => t.multikills_4k),
        richCount('k5', 'Aces', (t) => t.multikills_5k),
        statRow('pistol'),
        statRow('atk'),
        statRow('def'),
        statRow('atkkd'),
        statRow('defkd')
      ]
    },
    {
      key: 'clutches',
      title: 'Clutches won',
      note: 'Rounds where the player was the last one alive against that many enemies.',
      rows: [0, 1, 2, 3, 4].map(clutch)
    },
    {
      key: 'spike',
      title: 'Spike and economy',
      rows: [
        row('plants', 'Spike plants', (m) => whole(sum(m.rich, 'plants'))),
        row('defuses', 'Spike defuses', (m) => whole(sum(m.rich, 'defuses'))),
        row('ninja', 'Ninja defuses', (m) => whole(sum(m.rich, 'ninja_defuses')), 'Defuses with enemies still alive'),
        row('eco', 'Low-buy rounds won', (m) => share(sum(m.rich, 'eco_rounds_won'), sum(m.rich, 'eco_rounds_played')),
          'Rounds bought under 2,000 credits, pistol rounds included'),
        row('spent', 'Credits spent per round', (m) =>
          per(sum(m.rich, 'money_spent'), sum(m.rich, 'rounds_with_economy'), 0)),
        row('loadout', 'Loadout value per round', (m) =>
          per(sum(m.rich, 'loadout_value_total'), sum(m.rich, 'rounds_with_economy'), 0)),
        row('expensive', 'Most expensive death', (m) => whole(best(m.rich, 'most_expensive_death', (v) => Math.max(...v))),
          'Highest loadout value lost in one round')
      ]
    },
    {
      key: 'odds',
      title: 'Odds and ends',
      rows: [
        row('casts', 'Ability casts per game', (m) => {
          const cast = m.rich.filter((r) => typeof r.ability_casts === 'number');
          return per(sum(cast, 'ability_casts'), cast.length, 1);
        }),
        row('fastest', 'Fastest kill in a round', (m) => {
          const ms = best(m.rich, 'fastest_kill_ms', (v) => Math.min(...v));
          return ms === null ? '-' : `${pyFormat(ms / 1000, 1)}s`;
        }),
        row('longest', 'Longest kill', (m) => {
          const units = best(m.rich, 'longest_kill_distance', (v) => Math.max(...v));
          return units === null ? '-' : `${pyFormat(units / 100, 0)} m`;
        }, 'Game units converted at about 100 per meter'),
        row('ff', 'Friendly fire dealt', (m) => whole(sum(m.rich, 'friendly_fire_damage'))),
        row('ffr', 'Friendly fire taken', (m) => whole(sum(m.rich, 'friendly_fire_received'))),
        row('afk', 'AFK rounds', (m) => whole(sum(m.rich, 'afk_rounds')))
      ]
    }
  ];
  return {
    columns: byMode.map((m) => ({ mode: m.mode, label: modeName(m.mode), games: m.totals.games })),
    sections
  };
}

/** Kills by weapon over analysed games, most used first. */
export function weaponKills(rows: readonly MatchRow[]): { weapon: string; kills: number }[] {
  const totals = new Map<string, number>();
  for (const row of rows) {
    if (!row.has_rich || !row.weapon_kills) continue;
    for (const [weapon, kills] of Object.entries(row.weapon_kills)) {
      totals.set(weapon, (totals.get(weapon) ?? 0) + kills);
    }
  }
  return [...totals.entries()]
    .map(([weapon, kills]) => ({ weapon, kills }))
    .sort((a, b) => b.kills - a.kills || a.weapon.localeCompare(b.weapon));
}
