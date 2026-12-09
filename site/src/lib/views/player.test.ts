import { describe, expect, it } from 'vitest';
import type { MatchRow } from '#lib/data.js';
import { describe as describeStat, inline } from '#lib/squad.js';
import { STATS } from '#lib/stats/index.js';
import {
  buildScope,
  career,
  factorsView,
  levelsView,
  linkView,
  pendingGames,
  splitView,
  trendView,
  warmupView,
  weaponKills
} from './player.js';

const NOW = Date.parse('2026-12-01T00:00:00Z');
const HOUR = 3_600_000;

/** A competitive game `hoursAgo` before NOW; override any field. */
function game(hoursAgo: number, fields: Partial<MatchRow> = {}): MatchRow {
  return {
    puuid: 'a.0',
    match_id: `m${hoursAgo}`,
    mode: 'competitive',
    map: 'Ascent',
    agent: 'Omen',
    started_at: new Date(NOW - hoursAgo * HOUR).toISOString(),
    kills: 15,
    deaths: 15,
    assists: 5,
    score: 4000,
    headshots: 10,
    bodyshots: 30,
    legshots: 0,
    damage_made: 2600,
    damage_received: 2600,
    won: 1,
    rounds_played: 20,
    team: 'blue',
    has_rich: 0,
    ...fields
  } as MatchRow;
}

const scopeOf = (rows: MatchRow[], range = '90d') =>
  buildScope('Ada', rows, ['competitive', 'deathmatch', 'teamdeathmatch'], range, NOW, 'UTC');

describe('wording helpers', () => {
  it('lowercases a stat name inside a sentence but keeps acronyms', () => {
    expect(inline(STATS.hs)).toBe('headshot %');
    expect(inline(STATS.kd)).toBe('K/D');
    expect(inline(STATS.acs)).toBe('ACS');
    expect(inline(STATS.atkkd)).toBe('attack K/D');
  });

  it('describes a stat in the third person', () => {
    expect(describeStat(STATS.hs)).toBe('Share of hits that were headshots');
    expect(describeStat(STATS.atk)).toBe('Share of attacking rounds the team won');
    expect(describeStat(STATS.surv)).not.toMatch(/\byou\b/);
  });
});

describe('factorsView', () => {
  it('says how many results it needs below the minimum', () => {
    const view = factorsView(scopeOf([game(1), game(30, { won: 0 })]), 'competitive');
    expect(view.rows).toEqual([]);
    expect(view.title).toBe('Not enough Competitive results to compare wins with losses');
    expect(view.empty).toContain('1 win and 1 loss in this range, and it takes 5 of each');
  });

  it('headlines the stat that separates wins from losses, with pooled columns', () => {
    const rows: MatchRow[] = [];
    for (let i = 0; i < 6; i++) {
      // Wins: more kills, same everything else. Losses: fewer.
      rows.push(game(10 + i * 30, { won: 1, kills: 20 + i, deaths: 12 }));
      rows.push(game(20 + i * 30, { won: 0, kills: 10 + i, deaths: 12 }));
    }
    const view = factorsView(scopeOf(rows), 'competitive');
    expect(view.title).toMatch(/separates Ada's wins from losses the most$/);
    expect(view.subtitle).toBe('Ada, Competitive, the last 90 days, 6 wins and 6 losses');
    const kd = view.rows.find((r) => r.key === 'kd');
    expect(kd?.tone).toBe('measure');
    expect(kd?.cols?.[0]).toBe('1.88');
    expect(kd?.cols?.[1]).toBe('1.04');
    expect(kd?.cols?.[2]).toBe('6 / 6');
    // Stats that are identical in wins and losses are left out by the maths.
    expect(view.rows.some((r) => r.key === 'hs')).toBe(false);
    expect(view.notes.at(-1)).toMatch(/not proof of cause/);
  });
});

describe('levelsView', () => {
  it('counts what it has when there are too few games', () => {
    const view = levelsView(scopeOf([game(1), game(30)]), 'competitive', 'kd');
    expect(view.title).toBe('Not enough Competitive games with K/D');
    expect(view.empty).toContain('2 of the 12 decided games');
  });

  it('names a rising win rate and never calls uneven levels thirds', () => {
    const rows: MatchRow[] = [];
    // 15 games with distinct K/D; the top third wins, the bottom third loses.
    for (let i = 0; i < 15; i++) {
      rows.push(game(5 + i * 30, { kills: 5 + i, deaths: 10, won: i >= 10 ? 1 : i < 5 ? 0 : i % 2 }));
    }
    const view = levelsView(scopeOf(rows), 'competitive', 'kd');
    expect(view.title).toBe('Ada wins more often when K/D is high');
    expect(view.rows.map((r) => r.display)).toEqual(['0%', '60%', '100%']);
    expect(view.subtitle).toMatch(/15 games split into thirds$/);
    expect(view.overall).toBeCloseTo((8 / 15) * 100);
    expect(view.rows.every((r) => r.tone === 'measure')).toBe(true);
  });
});

describe('levelsView verdicts', () => {
  // 21 games in thirds by K/D, with the given wins in the low, middle and high third.
  const thirds = (wins: [number, number, number]) => {
    const rows: MatchRow[] = [];
    for (let i = 0; i < 21; i++) {
      const won = i % 7 < wins[Math.floor(i / 7)] ? 1 : 0;
      rows.push(game(5 + i * 30, { kills: 5 + i, deaths: 10, won }));
    }
    return levelsView(scopeOf(rows), 'competitive', 'kd');
  };

  it('calls a middle level a peak only when it stands clear of both ends', () => {
    expect(thirds([1, 5, 1]).title).toBe("Ada's win rate peaks in middle K/D games");
    // 57% in the middle against 71% at the top is a rise, not a turning point.
    const rise = thirds([1, 4, 5]);
    expect(rise.title).toBe('Ada wins more often when K/D is high');
    expect(rise.body.join(' ')).toContain('(57 pts)');
  });

  it('does not call near-equal middle and top levels a peak', () => {
    // 1 of 7, then 5 of 7, then 5 of 7: the last two are the same win rate.
    const view = thirds([1, 5, 5]);
    expect(view.rows.map((r) => r.display)).toEqual(['14%', '71%', '71%']);
    expect(view.title).toBe('Ada wins more often when K/D is high');
    expect(view.body.join(' ')).not.toMatch(/peaks|dips/);
  });

  it('names a dip and a falling win rate', () => {
    expect(thirds([5, 1, 5]).title).toBe("Ada's win rate dips in middle K/D games");
    expect(thirds([5, 4, 1]).title).toBe('Ada wins less often when K/D is high');
  });

  it('says so when the win rate barely moves', () => {
    expect(thirds([4, 4, 4]).title).toBe("Ada's win rate barely changes with K/D");
  });
});

describe('linkView', () => {
  it('refuses the same stat in the same mode', () => {
    const view = linkView(scopeOf([game(1)]), 'competitive', 'kd', 'competitive', 'kd');
    expect(view.rel).toBeNull();
    expect(view.empty).toMatch(/compare two different things/);
  });

  it('gives no verdict below the minimum points', () => {
    const view = linkView(scopeOf([game(1), game(30), game(60)]), 'competitive', 'kd', 'competitive', 'acs');
    expect(view.title).toBe('Too few games to relate Competitive K/D and Competitive ACS');
    expect(view.subtitle).toContain('needs 6 for a verdict');
    expect(view.clearTrend).toBe(false);
  });

  it('states the direction of a clear link', () => {
    const rows = Array.from({ length: 10 }, (_, i) =>
      game(5 + i * 30, { kills: 8 + i * 2, deaths: 12, score: 2500 + i * 400 })
    );
    const view = linkView(scopeOf(rows), 'competitive', 'kd', 'competitive', 'acs');
    expect(view.title).toBe('When Competitive K/D is higher, Competitive ACS tends to be higher');
    expect(view.body[0]).toMatch(/^Strong positive link \(r = \+1\.00\) across 10 games\.$/);
    expect(view.clearTrend).toBe(true);
  });
});

describe('warmupView', () => {
  it('leaves out games whose practice history is unknown and concludes nothing', () => {
    const view = warmupView(scopeOf([game(1), game(30)]), 'competitive');
    expect(view.groups).toEqual([]);
    expect(view.empty).toBe(
      'A comparison needs 4 measured games after a warm-up and 4 with no recorded warm-up.'
    );
    // Every stat is short by the same counts, so the body states them once.
    expect(view.body).toEqual(['0 games after a warm-up and 0 with no recorded warm-up.']);
    expect(view.notes[0]).toMatch(/^2 games left out: practice history does not cover/);
  });

  it('compares warm games with cold ones once both sides have enough', () => {
    const rows: MatchRow[] = [];
    for (let i = 0; i < 5; i++) {
      const at = 100 + i * 48;
      rows.push(game(at + 1, { mode: 'deathmatch', won: null, rounds_played: 0, match_id: `d${i}` }));
      rows.push(game(at, { practice_covered: 1, won: 1 }));
      rows.push(game(at + 24, { practice_covered: 1, won: i < 2 ? 1 : 0 }));
    }
    const view = warmupView(scopeOf(rows, 'all'), 'competitive');
    expect(view.title).toBe('Observed win rate: 100% after warm-up, 40% without');
    const win = view.groups.find((g) => g.stat === 'win');
    expect(win?.rows.map((r) => r.display)).toEqual(['100%', '40%']);
    expect(win?.rows[0].cols?.[1]).toEqual({ text: '▲ +60 pts', tone: 'good' });
    expect(win?.rows[1].tone).toBe('context');
  });
});

describe('splitView', () => {
  it('names best and worst only among groups with enough games', () => {
    const rows = [
      ...[1, 2, 3].map((i) => game(i * 30, { map: 'Bind', kills: 20, deaths: 10 })),
      ...[4, 5, 6].map((i) => game(i * 30, { map: 'Haven', kills: 10, deaths: 10 })),
      game(7 * 30, { map: 'Split', kills: 40, deaths: 10 })
    ];
    const view = splitView(scopeOf(rows, 'all'), 'competitive', 'kd', 'map');
    expect(view.title).toBe('K/D is best on Bind, worst on Haven');
    expect(view.rows.find((r) => r.key === 'Split')?.tone).toBe('context');
    expect(view.legend.map((l) => l.label)).toEqual(['K/D', 'Under 3 games']);
    expect(view.overall?.text).toBe('Overall 1.86');
  });

  it('states the eligible sample when round analysis is missing', () => {
    const rows = [game(1, { has_rich: 1, kast_rounds: 15 }), game(30), game(60)];
    const view = splitView(scopeOf(rows), 'competitive', 'kast', 'map');
    expect(view.body[0]).toBe('Overall: 75% across 1 game with KAST (3 games in range).');
    expect(view.notes[0]).toMatch(/^2 games here have no round analysis yet/);
  });
});

describe('trendView', () => {
  const color = () => 'blue';

  it('explains an empty range', () => {
    const view = trendView(scopeOf([]), 'hs', ['competitive'], 'game', color);
    expect(view.empty).toBe('Ada has no Competitive games in the last 90 days. Try a longer range or other modes.');
  });

  it('reports the level without a direction when there is no comparison', () => {
    const view = trendView(scopeOf([game(1), game(30)]), 'hs', ['competitive'], 'game', color);
    expect(view.title).toBe('Competitive headshot %: 25.0% over 2 games');
    expect(view.rows[0].change).toEqual({ text: '-', tone: 'muted' });
    expect(view.series[0].points).toHaveLength(2);
  });

  it('says where Riot publishes no data', () => {
    const dm = game(1, { mode: 'deathmatch', headshots: 0, bodyshots: 0, legshots: 0, rounds_played: 0, won: null });
    const view = trendView(scopeOf([dm]), 'hs', ['deathmatch'], 'game', color);
    expect(view.notes[0]).toMatch(/^Riot does not publish the data headshot % needs for Deathmatch games/);
    expect(view.empty).toBeDefined();
  });

  it('uses dates for daily points', () => {
    const view = trendView(scopeOf([game(1), game(30)]), 'kd', ['competitive'], 'day', color);
    expect(view.xKind).toBe('date');
    expect(view.series[0].points.map((p) => new Date(p.x).toISOString().slice(0, 10))).toEqual([
      '2026-11-29',
      '2026-11-30'
    ]);
  });
});

describe('career', () => {
  it('shows a dash, never a zero, where nothing was measured', () => {
    const rows = scopeOf([
      game(1, { has_rich: 1, kast_rounds: 14, first_bloods: 2, first_deaths: 1, clutches_attempted: [2, 1, 0, 0, 0], clutches_won: [1, 0, 0, 0, 0], plants: 3 }),
      game(2, { mode: 'deathmatch', won: null, rounds_played: 0, headshots: 0, bodyshots: 0, legshots: 0 })
    ]).rows;
    const table = career(rows, ['competitive', 'deathmatch']);
    const cell = (key: string) => table.sections.flatMap((s) => s.rows).find((r) => r.key === key)?.cells;
    expect(table.columns.map((c) => c.label)).toEqual(['Competitive', 'Deathmatch']);
    expect(cell('record')).toEqual(['1-0', '-']);
    expect(cell('hs')).toEqual(['25.0%', '-']);
    expect(cell('kast')).toEqual(['70%', '-']);
    expect(cell('fb')).toEqual(['2', '-']);
    expect(cell('clutch0')).toEqual(['1 of 2', '-']);
    expect(cell('clutch2')).toEqual(['0', '-']);
    expect(cell('plants')).toEqual(['3', '-']);
    expect(cell('analysed')).toEqual(['1 of 1', '-']);
    expect(cell('kills_total')).toEqual(['15', '15']);
  });

  it('adds up weapon kills from analysed games only', () => {
    const rows = [
      game(1, { has_rich: 1, weapon_kills: { Vandal: 9, Ghost: 2 } }),
      game(2, { has_rich: 1, weapon_kills: { Vandal: 4, Sheriff: 2 } }),
      game(3, { has_rich: 0, weapon_kills: { Odin: 50 } })
    ];
    expect(weaponKills(rows)).toEqual([
      { weapon: 'Vandal', kills: 13 },
      { weapon: 'Ghost', kills: 2 },
      { weapon: 'Sheriff', kills: 2 }
    ]);
  });
});

describe('pendingGames', () => {
  it('counts only games the chosen stat is waiting on', () => {
    const rows = [game(1), game(2, { has_rich: 1, analysis_version: 2, analysis_valid: true })];
    expect(pendingGames(rows, 'kd')).toBe(0);
    expect(pendingGames(rows, 'kast')).toBe(1);
  });
});
