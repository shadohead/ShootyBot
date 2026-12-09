// Pure formation aggregation. Exact team joins, pooled counts, cautious gates.
//
// A faithful port of the bot's position_insights.py. The site receives the
// already-computed per-round position facts (positions.py is not ported) and
// aggregates them here exactly as the bot does.

import { PyRandom } from './pyrandom';
import type { TimedRow } from './trends';

/**
 * The bot's positions.RULES_VERSION when this port was written. Facts from
 * other rule versions are stale; pass `rulesVersion` from the exported data
 * to follow the bot without a site release.
 */
export const RULES_VERSION = 'formations-2';

// Reviewable reporting safeguards, not proof of accuracy or causality.
export const MIN_SETUP_ROUNDS = 30;
export const MIN_GAMES = 5;
export const MIN_COVERAGE = 0.6;
export const MIN_LURK_ROUNDS = 20;
export const MIN_OTHER_ROUNDS = 30;
export const BOOTSTRAP_SAMPLES = 300;

/** One team's first-contact snapshot in one round, as stored by the bot. */
export interface FormationFact {
  match_id: string;
  /** 'red' or 'blue'. */
  team: string;
  round_index: number;
  /** 'attack', 'defense' or 'unknown'. */
  side: string;
  map: string;
  /** Whether this team won the round; null if undecided. */
  won: boolean | null;
  snapshot_ms: number | null;
  within_15s?: boolean | null;
  /** Players per callout region ('A', 'Mid', 'B', 'C', spawn names, '?' for unclear). */
  region_counts?: Readonly<Record<string, number>> | null;
  /** Sizes of the distance-based groups, largest first. */
  cluster_sizes?: readonly number[] | null;
  /** The possible lurk's puuid, when there is one. */
  isolated_puuid?: string | null;
  eligible: boolean;
  /** Why the round is not classified (empty when eligible). */
  excluded: readonly string[];
  rules_version: string;
  geometry_hash: string;
}

export interface FormationSummary {
  /** Decided rounds. */
  rounds: number;
  /** All rounds, decided or not. */
  observed: number;
  wins: number;
  /** Distinct games behind the decided rounds. */
  games: number;
  median_seconds: number | null;
  within_15s: number;
  /** Round win rate in percent; null with no decided rounds. */
  rate: number | null;
}

/** Python's `statistics.median`: the two middle values are averaged for even counts. */
function median(values: readonly number[]): number {
  const sorted = [...values].sort((a, b) => a - b);
  const middle = sorted.length >> 1;
  return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
}

function snapshotSeconds(facts: readonly FormationFact[]): number[] {
  const times: number[] = [];
  for (const f of facts) if (f.snapshot_ms != null) times.push(f.snapshot_ms / 1000);
  return times;
}

/** Pooled round counts and timing of a set of facts. */
export function summarizeFacts(facts: readonly FormationFact[]): FormationSummary {
  const decided = facts.filter((f) => f.won !== null);
  const wins = decided.filter((f) => f.won).length;
  const times = snapshotSeconds(facts);
  return {
    rounds: decided.length,
    observed: facts.length,
    wins,
    games: new Set(decided.map((f) => f.match_id)).size,
    median_seconds: times.length ? median(times) : null,
    within_15s: facts.filter((f) => f.within_15s).length,
    rate: decided.length ? (100 * wins) / decided.length : null
  };
}

/** Deterministic bounded match-cluster bootstrap; never resample rounds. */
export function bootstrapInterval(facts: readonly FormationFact[]): [low: number, high: number] | null {
  const groups = new Map<string, [wins: number, rounds: number]>();
  for (const f of facts) {
    if (f.won === null) continue;
    let group = groups.get(f.match_id);
    if (!group) groups.set(f.match_id, (group = [0, 0]));
    group[0] += Number(f.won);
    group[1] += 1;
  }
  const games = [...groups.values()];
  if (games.length < MIN_GAMES) return null;
  const rng = new PyRandom(783);
  const rates: number[] = [];
  for (let i = 0; i < BOOTSTRAP_SAMPLES; i++) {
    let wins = 0;
    let rounds = 0;
    for (let j = 0; j < games.length; j++) {
      const game = rng.choice(games);
      wins += game[0];
      rounds += game[1];
    }
    rates.push((100 * wins) / rounds);
  }
  rates.sort((a, b) => a - b);
  return [
    rates[Math.trunc(0.025 * rates.length)],
    rates[Math.trunc(0.975 * rates.length) - 1]
  ];
}

export const SITES = ['A', 'Mid', 'B', 'C'] as const;
const SPAWNS = ['Attacker Side', 'Defender Side'] as const;

// Shapes that mean the same on every map, so rounds pool across maps and timing.
export const STACKED = 'Stacked on one site';
export const TOGETHER = 'All 5 together';
export const LURK = '4 together + possible lurk';
export const APART = '4 together + 1 apart';
export const SPLITS: readonly string[] = ['Split 3-2', 'Split 3-1-1', 'Split 2-2-1'];
export const SPREAD = 'Spread out';
export const SHAPES: Readonly<Record<'attack' | 'defense', readonly string[]>> = {
  attack: [TOGETHER, LURK, APART, ...SPLITS, SPREAD],
  defense: [STACKED, TOGETHER, APART, ...SPLITS, SPREAD]
};

/** Stable select value for a map name ("Ascent" -> "ascent"). */
export function mapKey(name: unknown): string {
  return String(name || '').toLowerCase().replace(/[^a-z0-9]/g, '');
}

/**
 * The team's shape at the snapshot, independent of the map's callouts.
 *
 * Defense checks the site first: four or more defenders on one site is a stack
 * whether or not the fifth stands within grouping distance.
 */
export function shapeOf(fact: FormationFact): string {
  const sizes = fact.cluster_sizes || [];
  const counts = fact.region_counts || {};
  if (fact.side === 'defense' && ['A', 'B', 'C'].some((s) => (counts[s] ?? 0) >= 4)) {
    return STACKED;
  }
  if (sizes.length === 1 && sizes[0] === 5) return TOGETHER;
  if (fact.isolated_puuid) return LURK;
  if (sizes.length === 2 && sizes[0] === 4 && sizes[1] === 1) return APART;
  const name = `Split ${sizes.join('-')}`;
  return SPLITS.includes(name) ? name : SPREAD;
}

/**
 * Where the five stood by callout region, in map order: "A 2 · Mid 1 · B 2".
 * A player between callouts is "unclear" rather than guessed.
 */
export function siteSplit(fact: FormationFact): string {
  const counts = fact.region_counts || {};
  let total = 0;
  for (const count of Object.values(counts)) total += count;
  // Regions are coarse (A main and A lobby are both "A"), so a split shape can
  // sit in one region: name that as an area, not a count that reads as a stack.
  for (const site of SITES) {
    if ((counts[site] ?? 0) === total && total === 5) return `all around ${site}`;
  }
  const parts: string[] = [];
  for (const site of SITES) if (counts[site]) parts.push(`${site} ${counts[site]}`);
  let spawn = 0;
  for (const s of SPAWNS) spawn += counts[s] ?? 0;
  if (spawn) parts.push(`spawn ${spawn}`);
  if (counts['?']) parts.push(`unclear ${counts['?']}`);
  return parts.join(' · ');
}

export interface FormationOptions {
  /** Facts from another geometry are stale; null or omitted accepts any. */
  geometryHash?: string | null;
  /** Only games in which every member played on the same team. */
  allPresent?: boolean;
  /** A {@link mapKey} value; null or omitted keeps every map. */
  mapFilter?: string | null;
  /** The rules version that counts as current; defaults to {@link RULES_VERSION}. */
  rulesVersion?: string;
}

/** The selected members who shared a team in one match. */
export interface FormationGroup {
  match_id: string;
  /** 'red' or 'blue'. */
  team: string;
  /** Member id -> that member's row, in member order. */
  members: Map<string, TimedRow>;
}

export interface FormationScope {
  groups: FormationGroup[];
  /** Classified facts: current rules and geometry, and eligible. */
  facts: FormationFact[];
  /** Team-rounds in scope, including excluded and unanalysed ones. */
  total: number;
  classified: number;
  /** Reason -> team-rounds not classified (a round can have several reasons). */
  exclusions: Record<string, number>;
  /** Map -> classified share of its team-rounds. */
  coverage: Record<string, number>;
  /** Pooled across maps, so missing analysis on any map counts against it. */
  coverage_all: number;
  /** The distinct numbers of members present, ascending. */
  presence: number[];
  median_seconds: number | null;
  within_15s: number;
}

function increment(counter: Map<string, number>, key: string, by = 1): void {
  counter.set(key, (counter.get(key) ?? 0) + by);
}

// Match ids, teams and round indexes never contain a NUL, so joining on one
// gives each tuple a distinct key.
function teamKey(matchId: string, team: string): string {
  return `${matchId}\u0000${team}`;
}

/**
 * Do not use legacy equal-result team fallback for positional joins.
 */
export function formationScope(
  rowsByMember: ReadonlyMap<string, readonly TimedRow[]>,
  facts: readonly FormationFact[],
  mode: string,
  options: FormationOptions = {}
): FormationScope {
  const { geometryHash = null, allPresent = false, mapFilter = null } = options;
  const rulesVersion = options.rulesVersion ?? RULES_VERSION;
  const wanted = (mapName: unknown): boolean => mapFilter === null || mapKey(mapName) === mapFilter;

  const candidates = new Map<string, FormationGroup>();
  for (const [member, rows] of rowsByMember) {
    for (const row of rows) {
      const team = String(row.team || '').toLowerCase();
      if (
        row.mode === mode && (team === 'red' || team === 'blue') && row.puuid &&
        wanted(row.map)
      ) {
        const matchId = row.match_id as string;
        const key = teamKey(matchId, team);
        let group = candidates.get(key);
        if (!group) {
          candidates.set(key, (group = { match_id: matchId, team, members: new Map() }));
        }
        if (!group.members.has(member)) group.members.set(member, row);
      }
    }
  }
  const groups = new Map<string, FormationGroup>();
  for (const [key, group] of candidates) {
    const size = group.members.size;
    if (size >= 2 && (!allPresent || size === rowsByMember.size)) groups.set(key, group);
  }

  // One fact per match, team and round: the first stands.
  const unique = new Map<string, FormationFact>();
  const observed = new Map<string, number>();
  for (const f of facts) {
    const key = teamKey(f.match_id, f.team);
    if (!groups.has(key)) continue;
    const roundKey = `${key}\u0000${f.round_index}`;
    if (!unique.has(roundKey)) {
      unique.set(roundKey, f);
      increment(observed, key);
    }
  }
  const totals = new Map<string, number>();
  for (const [key, group] of groups) {
    const row = group.members.values().next().value as TimedRow;
    increment(totals, row.map || 'unknown', Math.max(row.rounds_played || 0, observed.get(key) ?? 0));
  }
  let total = 0;
  for (const n of totals.values()) total += n;

  const valid: FormationFact[] = [];
  const exclusions = new Map<string, number>();
  for (const f of unique.values()) {
    const current =
      f.rules_version === rulesVersion &&
      (geometryHash === null || f.geometry_hash === geometryHash);
    if (current && f.eligible) {
      valid.push(f);
    } else {
      for (const reason of current ? f.excluded : ['stale-analysis']) increment(exclusions, reason);
    }
  }
  increment(exclusions, 'not-analysed', Math.max(0, total - unique.size));
  const covered = new Map<string, number>();
  for (const f of valid) increment(covered, f.map);
  const coverage = new Map<string, number>();
  for (const [map, n] of totals) coverage.set(map, n ? (covered.get(map) ?? 0) / n : 0);
  const times = snapshotSeconds(valid);
  return {
    groups: [...groups.values()],
    facts: valid,
    total,
    classified: valid.length,
    exclusions: Object.fromEntries(exclusions),
    coverage: Object.fromEntries(coverage),
    coverage_all: total ? valid.length / total : 0,
    presence: [...new Set([...groups.values()].map((g) => g.members.size))].sort((a, b) => a - b),
    median_seconds: times.length ? median(times) : null,
    within_15s: valid.filter((f) => f.within_15s).length
  };
}

export interface SetupRow extends FormationSummary {
  side: 'attack' | 'defense';
  /** The shape (see {@link SHAPES}). */
  label: string;
  /** Share of the side's classified rounds in this shape. */
  share: number;
  /** The shape's most common site split (see {@link siteSplit}). */
  common_split: string;
  common_share: number;
  coverage: number;
  /** Whether the evidence gates are met; without them show counts only. */
  sufficient: boolean;
  /** Plausible range of the win rate, only above the gates. */
  interval: [low: number, high: number] | null;
}

export interface SetupFormations extends FormationScope {
  rows: SetupRow[];
}

/** Round win rate per side and shape, pooled across maps and timing. */
export function setupFormations(
  rowsByMember: ReadonlyMap<string, readonly TimedRow[]>,
  facts: readonly FormationFact[],
  mode: string,
  options: FormationOptions = {}
): SetupFormations {
  const scope = formationScope(rowsByMember, facts, mode, options);
  const buckets = new Map<string, FormationFact[]>();
  const sideTotals = new Map<string, number>();
  for (const f of scope.facts) {
    if (f.side !== 'attack' && f.side !== 'defense') continue;
    const key = `${f.side}\u0000${shapeOf(f)}`;
    const bucket = buckets.get(key);
    if (bucket) bucket.push(f);
    else buckets.set(key, [f]);
    increment(sideTotals, f.side);
  }
  const rows: SetupRow[] = [];
  for (const side of ['attack', 'defense'] as const) {
    for (const shape of SHAPES[side]) {
      const group = buckets.get(`${side}\u0000${shape}`);
      if (!group) continue;
      const totals = summarizeFacts(group);
      const coverage = scope.coverage_all;
      const enough =
        totals.rounds >= MIN_SETUP_ROUNDS && totals.games >= MIN_GAMES && coverage >= MIN_COVERAGE;
      // The most common split; the first seen stands among ties.
      const splits = new Map<string, number>();
      for (const f of group) increment(splits, siteSplit(f));
      let common = '';
      let count = 0;
      for (const [split, n] of splits) {
        if (n > count) [common, count] = [split, n];
      }
      rows.push({
        ...totals,
        side,
        label: shape,
        share: group.length / (sideTotals.get(side) as number),
        common_split: common,
        common_share: count / group.length,
        coverage,
        sufficient: enough,
        interval: enough ? bootstrapInterval(group) : null
      });
    }
  }
  return { ...scope, rows };
}

export interface LurkRow extends FormationSummary {
  member: string;
  /** The member's other attack rounds. */
  other: FormationSummary;
  attack_rounds: number;
  /** Share of the member's attack rounds as the possible lurk. */
  share: number;
  /** rate - other.rate; null when either is. */
  delta: number | null;
  coverage: number;
  /** Whether the evidence gates are met; without them show counts only. */
  sufficient: boolean;
  /** Plausible range of the win rate, only above the gates. */
  interval: [low: number, high: number] | null;
}

export interface LurkFormations extends FormationScope {
  rows: LurkRow[];
}

/**
 * Per member: attack rounds as the possible lurk against their other attack
 * rounds, pooled across maps and timing.
 */
export function lurkFormations(
  rowsByMember: ReadonlyMap<string, readonly TimedRow[]>,
  facts: readonly FormationFact[],
  mode: string,
  options: FormationOptions = {}
): LurkFormations {
  const scope = formationScope(rowsByMember, facts, mode, options);
  const groups = new Map(scope.groups.map((g) => [teamKey(g.match_id, g.team), g]));
  const buckets = new Map<string, [candidate: FormationFact[], other: FormationFact[]]>();
  for (const f of scope.facts) {
    if (f.side !== 'attack') continue;
    const group = groups.get(teamKey(f.match_id, f.team)) as FormationGroup;
    for (const [member, row] of group.members) {
      let bucket = buckets.get(member);
      if (!bucket) buckets.set(member, (bucket = [[], []]));
      bucket[f.isolated_puuid === row.puuid ? 0 : 1].push(f);
    }
  }
  const rows: LurkRow[] = [];
  for (const [member, [candidate, other]] of buckets) {
    const c = summarizeFacts(candidate);
    const o = summarizeFacts(other);
    const coverage = scope.coverage_all;
    const enough =
      c.rounds >= MIN_LURK_ROUNDS && o.rounds >= MIN_OTHER_ROUNDS &&
      Math.min(c.games, o.games) >= MIN_GAMES && coverage >= MIN_COVERAGE;
    const attack = c.observed + o.observed;
    rows.push({
      ...c,
      member,
      other: o,
      attack_rounds: attack,
      share: attack ? c.observed / attack : 0,
      delta: c.rate !== null && o.rate !== null ? c.rate - o.rate : null,
      coverage,
      sufficient: enough,
      interval: enough ? bootstrapInterval(candidate) : null
    });
  }
  // Most frequent possible lurk first, ties by member id.
  rows.sort(
    (a, b) =>
      (a.share > b.share ? -1 : a.share < b.share ? 1 : 0) ||
      (a.member < b.member ? -1 : a.member > b.member ? 1 : 0)
  );
  return { ...scope, rows };
}
