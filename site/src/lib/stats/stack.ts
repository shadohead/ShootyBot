// Stack insights: how a group of players does together.
//
// A faithful port of the bot's stack_insights.py, over the same per-match
// rows as trends, loaded once per stack member. Where insights answers
// questions about one player, each function here answers one question about
// the group:
//
// - winRateBySize - do you win more solo, as a duo, as a trio...?
// - pairSynergy - which pairs win together, against expectation?
// - compareWithWithout - how does each member play with the stack against
//   how they play without it?
// - memberImpact - whose stat separates stack wins from losses?
// - stackWinRateByMap - the stack's win rate on each map.
// - memberTrends - one stat over time per member, stack games only.
//
// Two members played a game *together* when both have a row for the same
// `match_id` on the same team (see sameTeam). A stack game is one match,
// counted once, however many members were in it.
//
// Everything here describes association in the group's own history. None of
// it proves cause, and small samples are noisy, so every result carries its
// sample size and the callers refuse to draw conclusions below the MIN_*
// thresholds. Rows must come from trends.filterRows (they need `_t`).
//
// Member ids are roster slugs. Member-keyed collections are Maps, because
// their order is the stack order and a plain object would reorder keys that
// look like integers.

import { gameValue, pooled, winFactors } from './insights';
import type { Group } from './insights';
import { STATS, buildSeries, rowContributes } from './trends';
import type { Row, StatKey, TimedRow } from './trends';

// Smallest group sizes worth trusting. Groups below these are still shown by
// the callers, drawn gray, but never named best or worst.
/** Per stack size, per pair, per member and side. */
export const MIN_GROUP_GAMES = 5;
/** Per map (mirrors the insights breakdown). */
export const MIN_MAP_GAMES = 3;

const SIZE_LABELS: Readonly<Record<number, string>> = { 1: 'Solo', 2: 'Duo', 3: 'Trio' };

export function sizeLabel(size: number): string {
  return SIZE_LABELS[size] ?? `${size}-stack`;
}

// ---------------------------------------------------------------------------
// Who played together
// ---------------------------------------------------------------------------

function teamOf(row: Row): string | null {
  const team = row.team;
  if (!team || typeof team !== 'string') return null;
  return team.toLowerCase() || null;
}

/**
 * Whether two rows from one match put their players on the same team.
 *
 * When both rows know their team (`team`, stored with new rows) that
 * decides it. Older rows have no team, so they fall back to the result:
 * teammates share it, so equal non-null `won` means together. Rows that
 * cannot be decided either way are not together, and free-for-all
 * deathmatch has no teams at all.
 */
export function sameTeam(a: Row, b: Row): boolean {
  if (a.mode === 'deathmatch' || b.mode === 'deathmatch') return false;
  const teamA = teamOf(a);
  const teamB = teamOf(b);
  if (teamA && teamB) return teamA === teamB;
  return a.won != null && b.won != null && a.won === b.won;
}

/** One match played together by two or more stack members, counted once. */
export interface StackGame {
  match_id: string;
  mode: string | null;
  map: string | null;
  /** Earliest start among the members' rows, UTC epoch ms. */
  dt: number;
  /** The shared result; null if undecided. */
  won: number | null;
  /** Members in this game, in stack order. */
  member_ids: string[];
  /** Member id -> that member's row. */
  rows: Map<string, TimedRow>;
}

/** A Riot account linked to more than one member: [puuid, member ids]. */
export type Overlap = [puuid: string, member_ids: string[]];

/** Everything the views need: per-member rows plus the shared games. */
export interface StackData {
  member_ids: string[];
  rows_by_member: Map<string, TimedRow[]>;
  games: StackGame[];
  /** Their rows are left out entirely (see {@link buildStackData}). */
  overlaps: Overlap[];
}

/** A member's row in one match. */
export type MatchEntry = [member_id: string, row: TimedRow];

/**
 * Riot accounts appearing under more than one member, in stack order.
 *
 * One Riot player linked to two members must never count as two stack
 * members: their identity in a match is ambiguous, so callers drop those
 * rows and tell the user rather than fabricate a duo from one player.
 */
export function overlappingPuuids(
  rowsByMember: ReadonlyMap<string, readonly TimedRow[]>
): Overlap[] {
  const owners = new Map<string, string[]>();
  for (const [memberId, rows] of rowsByMember) {
    const puuids = new Set<string>();
    for (const row of rows) if (row.puuid) puuids.add(row.puuid);
    for (const puuid of puuids) {
      const members = owners.get(puuid);
      if (members) members.push(memberId);
      else owners.set(puuid, [memberId]);
    }
  }
  return [...owners.entries()]
    .filter(([, members]) => members.length > 1)
    .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
}

/**
 * Group per-member rows into the stack games they shared.
 *
 * `rowsByMember` maps a member id to that member's rows across all of
 * their linked accounts (each row carries its `puuid` and `match_id`),
 * so a member on an alt account still counts as themselves. A Riot account
 * linked to two members is ambiguous, so its rows are dropped before
 * anything is counted and reported in `StackData.overlaps`. Rows for one
 * match are grouped by {@link groupMatchEntries}, so two members on
 * opposing teams (a custom game) form separate groups, and a group only
 * becomes a stack game when it holds at least two members.
 */
export function buildStackData(
  rowsByMember: ReadonlyMap<string, readonly TimedRow[]>
): StackData {
  const memberIds = [...rowsByMember.keys()];
  const overlaps = overlappingPuuids(rowsByMember);
  const ambiguous = new Set(overlaps.map(([puuid]) => puuid));
  const kept = new Map<string, TimedRow[]>();
  for (const [memberId, rows] of rowsByMember) {
    kept.set(memberId, rows.filter((r) => r.puuid == null || !ambiguous.has(r.puuid)));
  }
  const byMatch = new Map<string, MatchEntry[]>();
  for (const [memberId, rows] of kept) {
    for (const row of rows) {
      if (row.match_id && row.mode !== 'deathmatch') {
        const entries = byMatch.get(row.match_id);
        if (entries) entries.push([memberId, row]);
        else byMatch.set(row.match_id, [[memberId, row]]);
      }
    }
  }

  const games: StackGame[] = [];
  for (const [matchId, entries] of byMatch) {
    for (const group of groupMatchEntries(entries)) {
      const rows = new Map<string, TimedRow>();
      for (const [memberId, row] of group) {
        // A member with two accounts in one game is still one member
        // of the stack; the first row stands for them.
        if (!rows.has(memberId)) rows.set(memberId, row);
      }
      if (rows.size < 2) continue;
      const present = memberIds.filter((m) => rows.has(m));
      const groupRows = [...rows.values()];
      const results = new Set<number>();
      for (const row of groupRows) if (row.won != null) results.add(row.won);
      const first = rows.get(present[0]) as TimedRow;
      games.push({
        match_id: matchId,
        mode: first.mode ?? null,
        map: groupRows.find((r) => r.map)?.map ?? null,
        dt: Math.min(...groupRows.map((r) => r._t)),
        won: results.size === 1 ? [...results][0] : null,
        member_ids: present,
        rows: new Map(present.map((m) => [m, rows.get(m) as TimedRow]))
      });
    }
  }
  games.sort(
    (a, b) => a.dt - b.dt || (a.match_id < b.match_id ? -1 : a.match_id > b.match_id ? 1 : 0)
  );
  return { member_ids: memberIds, rows_by_member: kept, games, overlaps };
}

/**
 * Split one match's `[member id, row]` entries into team groups.
 *
 * Known teams are partitioned first, so known opponents can never merge.
 * A row with no team joins a known partition only when its result is
 * compatible with exactly one of them; the old pairwise fallback was not
 * transitive, and a union-find over it could chain an unknown row into
 * merging red with blue. With at most one known partition, leftover rows
 * still group by their shared result (the legacy fallback); with two,
 * an ambiguous row stays on its own. Two entries with the same `puuid`
 * are one in-game player, so only the first (in stack order) stands.
 */
export function groupMatchEntries(entries: readonly MatchEntry[]): MatchEntry[][] {
  const seenPuuids = new Set<string>();
  const unique: MatchEntry[] = [];
  for (const entry of entries) {
    const puuid = entry[1].puuid;
    if (puuid) {
      if (seenPuuids.has(puuid)) continue;
      seenPuuids.add(puuid);
    }
    unique.push(entry);
  }

  const known = new Map<string, MatchEntry[]>();
  const unknown: MatchEntry[] = [];
  for (const entry of unique) {
    const team = teamOf(entry[1]);
    if (team) {
      const group = known.get(team);
      if (group) group.push(entry);
      else known.set(team, [entry]);
    } else {
      unknown.push(entry);
    }
  }

  const compatible = (row: TimedRow, group: readonly MatchEntry[]): boolean => {
    if (row.won == null) return false;
    const results = new Set<number>();
    for (const [, r] of group) if (r.won != null) results.add(r.won);
    return results.size === 1 && results.has(row.won);
  };

  const groups = [...known.values()];
  const leftover: MatchEntry[] = [];
  for (const entry of unknown) {
    const matches = groups.filter((group) => compatible(entry[1], group));
    if (matches.length === 1) matches[0].push(entry);
    else leftover.push(entry);
  }
  if (known.size < 2) {
    const byResult = new Map<number, MatchEntry[]>();
    for (const entry of leftover) {
      const won = entry[1].won;
      if (won != null) {
        const group = byResult.get(won);
        if (group) group.push(entry);
        else byResult.set(won, [entry]);
      } else {
        groups.push([entry]);
      }
    }
    groups.push(...byResult.values());
  } else {
    for (const entry of leftover) groups.push([entry]);
  }
  return groups;
}

export function gamesInMode(data: StackData, mode: string): StackGame[] {
  return data.games.filter((g) => g.mode === mode);
}

/** A member's own rows from their stack games in `mode` (one per game). */
function stackRows(data: StackData, memberId: string, mode: string): TimedRow[] {
  const rows: TimedRow[] = [];
  for (const game of data.games) {
    const row = game.rows.get(memberId);
    if (game.mode === mode && row) rows.push(row);
  }
  return rows;
}

/** A member's `mode` rows with no other stack member on their team. */
function soloRows(data: StackData, memberId: string, mode: string): TimedRow[] {
  const shared = new Set<string>();
  for (const game of data.games) if (game.rows.has(memberId)) shared.add(game.match_id);
  return (data.rows_by_member.get(memberId) ?? []).filter(
    (r) => r.mode === mode && (r.match_id == null || !shared.has(r.match_id))
  );
}

/** [wins, decided games] over rows that carry a result. */
function decided(rows: readonly TimedRow[]): [wins: number, decided: number] {
  return [rows.filter((r) => r.won === 1).length, rows.filter((r) => r.won != null).length];
}

// ---------------------------------------------------------------------------
// Win rate by stack size
// ---------------------------------------------------------------------------

export interface SizeGroup {
  size: number;
  label: string;
  /** Decided games (the win rate's denominator). */
  games: number;
  wins: number;
  /** wins / games * 100; null with no decided games. */
  win_rate: number | null;
}

function winRate(wins: number, games: number): number | null {
  return games ? (wins / games) * 100 : null;
}

/**
 * Win rate solo and at each stack size the group can reach, in `mode`.
 *
 * Solo pools every member's games with no other stack member, so it counts
 * member-games; each bigger size counts stack games once, however many
 * members played. Sizes with no decided games are left out.
 */
export function winRateBySize(data: StackData, mode: string): SizeGroup[] {
  const groups: SizeGroup[] = [];
  const solo = data.member_ids.flatMap((memberId) => soloRows(data, memberId, mode));
  const [wins, games] = decided(solo);
  if (games) {
    groups.push({ size: 1, label: sizeLabel(1), games, wins, win_rate: winRate(wins, games) });
  }
  for (let size = 2; size <= data.member_ids.length; size++) {
    const decidedGames = gamesInMode(data, mode).filter(
      (g) => g.member_ids.length === size && g.won !== null
    );
    if (decidedGames.length) {
      const sizeWins = decidedGames.filter((g) => g.won === 1).length;
      groups.push({
        size,
        label: sizeLabel(size),
        games: decidedGames.length,
        wins: sizeWins,
        win_rate: winRate(sizeWins, decidedGames.length)
      });
    }
  }
  return groups;
}

// ---------------------------------------------------------------------------
// Pair synergy
// ---------------------------------------------------------------------------

export interface PairResult {
  a: string;
  b: string;
  /** Decided games together. */
  games: number;
  wins: number;
  /** The average pair's win rate (all pairs pooled). */
  baseline: number | null;
  /** wins / games * 100; null with no decided games together. */
  win_rate: number | null;
  /** win_rate - baseline; null when either is. */
  delta: number | null;
}

/** A member's win rate over all of their decided `mode` games. */
export function ownWinRate(data: StackData, memberId: string, mode: string): number | null {
  return pooled(
    STATS.win,
    (data.rows_by_member.get(memberId) ?? []).filter((r) => r.mode === mode)
  );
}

/**
 * Every pair's win rate together against the average pair's.
 *
 * A pair's games are the stack games both members played in, at any stack
 * size. The baseline pools every pair's games, so it weighs each stack
 * game as many times as it holds pairs, exactly as the pairs themselves
 * do: a 5-stack game counts for ten pairs and a duo game for one. Against
 * a per-game baseline every pair would look good whenever big stacks win
 * more; against the members' own win rates a pair would be credited with
 * whoever else tends to play alongside them. Sorted best first; pairs
 * with no decided games together come last.
 */
export function pairSynergy(data: StackData, mode: string): PairResult[] {
  const games = gamesInMode(data, mode).filter((g) => g.won !== null);
  const counts: [a: string, b: string, games: number, wins: number][] = [];
  data.member_ids.forEach((a, i) => {
    for (const b of data.member_ids.slice(i + 1)) {
      const together = games.filter((g) => g.rows.has(a) && g.rows.has(b));
      counts.push([a, b, together.length, together.filter((g) => g.won === 1).length]);
    }
  });
  let total = 0;
  let totalWins = 0;
  for (const [, , n, wins] of counts) {
    total += n;
    totalWins += wins;
  }
  const baseline = total ? (totalWins / total) * 100 : null;
  const pairs = counts.map(([a, b, n, wins]): PairResult => {
    const rate = winRate(wins, n);
    return {
      a, b, games: n, wins, baseline,
      win_rate: rate,
      delta: rate === null || baseline === null ? null : rate - baseline
    };
  });
  // Best first, pairs with no games last, ties by most games together.
  pairs.sort(
    (p, q) =>
      Number(p.win_rate === null) - Number(q.win_rate === null) ||
      descending(p.win_rate || 0, q.win_rate || 0) ||
      descending(p.games, q.games)
  );
  return pairs;
}

/** Sort key descending, keeping the input order of equal keys. */
function descending(a: number, b: number): number {
  return a > b ? -1 : a < b ? 1 : 0;
}

// ---------------------------------------------------------------------------
// With the stack vs without it
// ---------------------------------------------------------------------------

export interface MemberCompare {
  member_id: string;
  with_stack: number | null;
  without_stack: number | null;
  /** Stack games carrying the stat's inputs. */
  with_games: number;
  /** Other games carrying the stat's inputs. */
  without_games: number;
  /** with_stack - without_stack; null when either is. */
  delta: number | null;
}

/**
 * One stat per member: in their stack games against their other games.
 *
 * Both sides are pooled from counts over the member's own rows in `mode`
 * that carry the stat's inputs, in stack order. The game counts are those
 * eligible games, so thresholds never credit unmeasured games (one
 * analysed KAST game plus four unanalysed ones counts as one game).
 */
export function compareWithWithout(
  data: StackData,
  mode: string,
  statKey: StatKey
): MemberCompare[] {
  const stat = STATS[statKey];
  return data.member_ids.map((memberId) => {
    const withRows = stackRows(data, memberId, mode).filter((r) => rowContributes(statKey, r));
    const withoutRows = soloRows(data, memberId, mode).filter((r) => rowContributes(statKey, r));
    const withStack = pooled(stat, withRows);
    const withoutStack = pooled(stat, withoutRows);
    return {
      member_id: memberId,
      with_stack: withStack,
      without_stack: withoutStack,
      with_games: withRows.length,
      without_games: withoutRows.length,
      delta: withStack === null || withoutStack === null ? null : withStack - withoutStack
    };
  });
}

// ---------------------------------------------------------------------------
// Who swings the result
// ---------------------------------------------------------------------------

export interface MemberImpact {
  member_id: string;
  /** Stat pooled over the member's stack wins. */
  in_wins: number;
  /** Stat pooled over the member's stack losses. */
  in_losses: number;
  /** Stack wins carrying the stat's inputs. */
  wins: number;
  losses: number;
  /** Standardised gap between wins and losses; +/-Infinity for complete separation. */
  effect: number;
  /** in_wins - in_losses. */
  gap: number;
  /** Every stack win shares one value and every loss another. */
  separated: boolean;
}

/**
 * Per member, stack wins and losses in `mode` with a measured value.
 *
 * These are the samples {@link memberImpact} can actually use (a defined
 * per-game value on each side), as opposed to every decided stack game:
 * five stack wins where only one game was analysed are one measured win.
 */
export function impactSamples(
  data: StackData,
  mode: string,
  statKey: StatKey
): Map<string, [wins: number, losses: number]> {
  const stat = STATS[statKey];
  const samples = new Map<string, [number, number]>();
  for (const memberId of data.member_ids) {
    const rows = stackRows(data, memberId, mode);
    const measured = (won: number): number =>
      rows.filter((r) => r.won === won && gameValue(stat, r) !== null).length;
    samples.set(memberId, [measured(1), measured(0)]);
  }
  return samples;
}

/**
 * Each member's stat in stack wins against stack losses, ranked by how
 * sharply it separates the two.
 *
 * The ranking reuses insights.winFactors on each member's own stack-game
 * rows, so the effect is the same Cohen's d as the single-player view, with
 * the same minimum wins and losses per member. Members below that minimum
 * are left out.
 */
export function memberImpact(data: StackData, mode: string, statKey: StatKey): MemberImpact[] {
  const impacts: MemberImpact[] = [];
  for (const memberId of data.member_ids) {
    const factors = winFactors(stackRows(data, memberId, mode), [statKey]);
    if (factors.length) {
      const factor = factors[0];
      impacts.push({
        member_id: memberId,
        in_wins: factor.in_wins,
        in_losses: factor.in_losses,
        wins: factor.wins,
        losses: factor.losses,
        effect: factor.effect,
        gap: factor.gap,
        separated: factor.separated
      });
    }
  }
  impacts.sort((a, b) => descending(Math.abs(a.effect), Math.abs(b.effect)));
  return impacts;
}

// ---------------------------------------------------------------------------
// Maps
// ---------------------------------------------------------------------------

/**
 * The stack's win rate on each map in `mode`, best first.
 *
 * Stack games only, counted once each. Returns insights Group rows so the
 * breakdown list chart can draw them unchanged.
 */
export function stackWinRateByMap(data: StackData, mode: string): Group[] {
  const byMap = new Map<string, StackGame[]>();
  for (const game of gamesInMode(data, mode)) {
    if (game.won === null) continue;
    const label = game.map || 'Unknown';
    const games = byMap.get(label);
    if (games) games.push(game);
    else byMap.set(label, [game]);
  }
  const groups: Group[] = [];
  for (const [label, games] of byMap) {
    groups.push({
      label,
      value: (games.filter((g) => g.won === 1).length / games.length) * 100,
      games: games.length
    });
  }
  return groups.sort(
    (a, b) =>
      descending(a.value || 0, b.value || 0) ||
      (a.label < b.label ? -1 : a.label > b.label ? 1 : 0)
  );
}

// ---------------------------------------------------------------------------
// Trend with the stack
// ---------------------------------------------------------------------------

export interface MemberTrend {
  member_id: string;
  /** [week start 'YYYY-MM-DD' (a Monday), value, games]. */
  points: [week: string, value: number, games: number][];
  /** Stack games behind the line. */
  games: number;
  /** Stat over the whole range. */
  overall: number | null;
  /** Stat over the latest window. */
  recent: number | null;
  /** Stat over the window before. */
  previous: number | null;
  /** Games per window (0 = none). */
  window: number;
  /** recent - previous; null without a comparison. */
  delta: number | null;
}

/**
 * Weekly values of one stat per member, over their stack games only.
 *
 * Bucketing and the recent-vs-previous comparison come from
 * trends.buildSeries, so a week's value is pooled from counts, never an
 * average of per-game percentages. Members with no stack games carrying
 * the stat are left out.
 */
export function memberTrends(data: StackData, mode: string, statKey: StatKey): MemberTrend[] {
  const trends: MemberTrend[] = [];
  for (const memberId of data.member_ids) {
    const series = buildSeries(stackRows(data, memberId, mode), statKey, [mode], 'week');
    if (!series.length || !series[0].points.length) continue;
    const found = series[0];
    trends.push({
      member_id: memberId,
      points: found.points.map((p) => [p.x as string, p.value, p.games]),
      games: found.games_with_data,
      overall: found.overall,
      recent: found.recent,
      previous: found.previous,
      window: found.window,
      delta: found.delta
    });
  }
  return trends;
}
