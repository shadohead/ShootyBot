// The squad page: one scoreboard line per member, and the games they shared.
import type { MatchRow, MemberMeta, Meta, Rank } from '#lib/data.js';
import {
  STATS,
  accumulate,
  buildStackData,
  filterRows,
  type StackGame,
  type TimedRow,
  type Totals
} from '#lib/stats/index.js';

export type ScoreLine = {
  member: MemberMeta;
  rank: Rank | null;
  totals: Totals;
  /** Results of the latest decided games, oldest first: true is a win. */
  form: boolean[];
  last: number | null;
};

export type Lineup = {
  key: string;
  member_ids: string[];
  games: number;
  decided: number;
  wins: number;
  last: number;
};

export type SquadView = {
  lines: ScoreLine[];
  /** Games two or more members shared, newest first. */
  shared: StackGame[];
  lineups: Lineup[];
};

const FORM_GAMES = 10;

/** The best-placed account's rank: a member is as good as their main. */
export function memberRank(member: MemberMeta): Rank | null {
  const ranked = member.accounts.map((a) => a.rank).filter((r): r is Rank => !!r && !!r.tier);
  return ranked.sort((a, b) => tierOrder(b.tier) - tierOrder(a.tier) || (b.rr ?? 0) - (a.rr ?? 0))[0] ?? null;
}

const TIERS = [
  'iron', 'bronze', 'silver', 'gold', 'platinum', 'diamond', 'ascendant', 'immortal', 'radiant'
];

function tierOrder(tier: string | null): number {
  if (!tier) return -1;
  const [name, division] = tier.toLowerCase().split(' ');
  const index = TIERS.indexOf(name);
  return index < 0 ? -1 : index * 10 + (Number(division) || 0);
}

export function buildSquad(
  meta: Meta,
  roster: ReadonlyMap<string, MatchRow[]>,
  mode: string,
  range: string,
  now: number
): SquadView {
  const timed = new Map<string, TimedRow[]>();
  for (const member of meta.members) {
    timed.set(member.id, filterRows(roster.get(member.id) ?? [], [mode], range, now, meta.timezone));
  }
  const lines = meta.members.map((member): ScoreLine => {
    const rows = timed.get(member.id) ?? [];
    const decided = rows.filter((r) => r.won != null);
    return {
      member,
      rank: memberRank(member),
      totals: accumulate(rows),
      form: decided.slice(-FORM_GAMES).map((r) => r.won === 1),
      last: rows.length ? rows[rows.length - 1]._t : null
    };
  });

  const data = buildStackData(timed);
  const shared = [...data.games].reverse();
  const byLineup = new Map<string, Lineup>();
  for (const game of data.games) {
    const key = game.member_ids.join(',');
    let lineup = byLineup.get(key);
    if (!lineup) {
      lineup = { key, member_ids: game.member_ids, games: 0, decided: 0, wins: 0, last: game.dt };
      byLineup.set(key, lineup);
    }
    lineup.games += 1;
    if (game.won != null) {
      lineup.decided += 1;
      lineup.wins += game.won ? 1 : 0;
    }
    lineup.last = Math.max(lineup.last, game.dt);
  }
  const lineups = [...byLineup.values()].sort((a, b) => b.games - a.games || b.last - a.last);
  return { lines, shared, lineups };
}

export const stat = (key: keyof typeof STATS, totals: Totals) => STATS[key].compute(totals);
