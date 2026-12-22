// Wording and state logic of the stacks page, on small synthetic histories.
import { describe, expect, it } from 'vitest';
import {
  STATS,
  type FormationFact,
  type FormationGroup,
  type FormationSummary,
  type LurkFormations,
  type LurkRow,
  type Row,
  type SetupFormations,
  type SetupRow
} from '#lib/stats/index.js';
import { CAVEAT } from './finding.js';
import {
  buildScope,
  compareView,
  deltaCell,
  duosView,
  impactView,
  lurkTitle,
  lurkView,
  mapsView,
  mutedDeltaCell,
  parseMembers,
  pendingGames,
  setupsTitle,
  setupsView,
  statsFor,
  subtitleOf,
  togetherView,
  trendView,
  unanalysedGames,
  type BarView,
  type StackMember,
  type StackScope
} from './stack.js';

const NOW = Date.parse('2026-12-01T00:00:00Z');
const HOUR = 3_600_000;

const ROSTER: StackMember[] = [
  { id: 'ann', name: 'Ann', accounts: [{ key: 'ann.0' }] },
  { id: 'bo', name: 'Bo', accounts: [{ key: 'bo.0' }] },
  { id: 'cy', name: 'Cy', accounts: [{ key: 'cy.0' }] }
];

type Game = {
  /** Member ids in the game, all on one team. */
  who: string[];
  won?: 0 | 1 | null;
  map?: string;
  /** Combat score per member (20 rounds, so ACS is score / 20); default 4000. */
  score?: Record<string, number>;
  /** Extra columns per member. */
  extra?: Record<string, Partial<Row>>;
  rounds?: number;
};

/** Per-member rows for a list of games, one every six hours, the last just before NOW. */
function history(games: Game[], roster = ROSTER): Map<string, Row[]> {
  const rows = new Map<string, Row[]>(roster.map((m) => [m.id, []]));
  games.forEach((game, i) => {
    const started = new Date(NOW - (games.length - i) * 6 * HOUR).toISOString();
    for (const id of game.who) {
      rows.get(id)!.push({
        puuid: `${id}.0`,
        match_id: `match-${i}`,
        mode: 'competitive',
        map: game.map ?? 'Ascent',
        started_at: started,
        kills: 15,
        deaths: 15,
        assists: 5,
        score: game.score?.[id] ?? 4000,
        rounds_played: game.rounds ?? 20,
        won: game.won === undefined ? 1 : game.won,
        team: 'red',
        ...game.extra?.[id]
      });
    }
  });
  return rows;
}

const times = (n: number, game: Game): Game[] => Array.from({ length: n }, () => ({ ...game }));

function scopeOf(games: Game[], selected = ['ann', 'bo'], roster = ROSTER): StackScope {
  const selection = buildScope(roster, history(games, roster), selected, {
    mode: 'competitive',
    modeLabel: 'Competitive',
    modes: ['competitive'],
    range: 'all',
    span: 'all time',
    now: NOW,
    timeZone: 'UTC'
  });
  if (!selection.scope) throw new Error('expected a usable stack');
  return selection.scope;
}

const tones = (view: BarView) => view.rows.filter((r) => !r.heading).map((r) => r.tone);
const hasDigit = (text: string) => /\d/.test(text);
/** Small print keeps short runs of numbers together with no-break spaces. */
const plain = (text?: string) => text?.replaceAll('\u00a0', ' ');

describe('parseMembers', () => {
  const ids = ['ann', 'bo', 'cy', 'di', 'ed', 'flo'];
  it('preselects nothing without the parameter, unless the roster is exactly two', () => {
    expect(parseMembers(null, ids)).toEqual([]);
    expect(parseMembers(null, ['ann', 'bo'])).toEqual(['ann', 'bo']);
    expect(parseMembers(null, ['ann'])).toEqual([]);
  });
  it('keeps known ids once each, in roster order, with no upper limit', () => {
    expect(parseMembers('cy,ann,cy,nobody', ids)).toEqual(['ann', 'cy']);
    expect(parseMembers('flo,ed,di,cy,bo,ann', ids)).toEqual(['ann', 'bo', 'cy', 'di', 'ed', 'flo']);
    expect(parseMembers('', ids)).toEqual([]);
  });
});

describe('buildScope', () => {
  const options = {
    mode: 'competitive',
    modeLabel: 'Competitive',
    modes: ['competitive', 'deathmatch'],
    range: 'all',
    span: 'all time',
    now: NOW,
    timeZone: 'UTC'
  };

  it('names members without history and leaves them out', () => {
    const rows = history(times(3, { who: ['ann', 'bo'] }));
    const selection = buildScope(ROSTER, rows, ['ann', 'bo', 'cy'], options);
    expect(selection.scope?.memberIds).toEqual(['ann', 'bo']);
    expect(selection.footer).toEqual(['Cy has no saved games yet.']);
    expect(togetherView(selection.scope!).notes).toContain('Cy has no saved games yet.');
  });

  it('needs two members with saved games', () => {
    const rows = history(times(3, { who: ['ann'] }));
    const roster = [...ROSTER.slice(0, 2), { id: 'cy', name: 'Cy', accounts: [] }];
    const selection = buildScope(roster, rows, ['ann', 'bo', 'cy'], options);
    expect(selection.scope).toBeNull();
    expect(selection.footer).toEqual(['Bo has no saved games yet.', 'Cy has no linked account.']);
  });

  it('warns about a Riot account linked to two members', () => {
    const roster = [ROSTER[0], { id: 'bo', name: 'Bo', accounts: [{ key: 'ann.0' }] }];
    const rows = history(times(2, { who: ['ann', 'bo'] }));
    const selection = buildScope(roster, rows, ['ann', 'bo'], options);
    expect(selection.footer[0]).toBe(
      'Ann and Bo have the same Riot account linked, so its games are left out rather than counted for two members.'
    );
  });

  it('never counts free-for-all deathmatch, and keeps empty members for formation views', () => {
    const rows = history(times(2, { who: ['ann', 'bo'] }));
    rows.get('ann')!.push({ ...rows.get('ann')![0], match_id: 'dm', mode: 'deathmatch' });
    const selection = buildScope(ROSTER, rows, ['ann', 'bo', 'cy'], { ...options, formations: true });
    const data = selection.scope!.data;
    expect(data.rows_by_member.get('ann')!.every((r) => r.mode !== 'deathmatch')).toBe(true);
    expect([...data.rows_by_member.keys()]).toEqual(['ann', 'bo', 'cy']);
    expect(selection.scope!.memberIds).toEqual(['ann', 'bo']);
  });

  it('puts the names, mode, range and games together in the subtitle', () => {
    const scope = scopeOf(times(3, { who: ['ann', 'bo'] }));
    expect(subtitleOf(scope)).toBe('Ann and Bo, Competitive, all time, 3 games together');
  });
});

describe('deltaCell', () => {
  const win = STATS.win;
  it('keeps unavailable, same, small and notable changes apart', () => {
    expect(deltaCell(win, null, 50)).toEqual({ text: '-', tone: 'muted' });
    expect(deltaCell(win, 0.3, 50)).toEqual({ text: 'Same', tone: 'muted' });
    // Under 5% of the reference: the signed number, no verdict.
    expect(deltaCell(win, 2, 50)).toBe('+2 pts');
    expect(deltaCell(win, 12, 50)).toEqual({ text: '▲ +12 pts', tone: 'good' });
    expect(deltaCell(win, -12, 50)).toEqual({ text: '▼ -12 pts', tone: 'bad' });
  });
  it('never colours or arrows a below-threshold change', () => {
    expect(mutedDeltaCell(win, 40)).toEqual({ text: '+40 pts', tone: 'muted' });
    expect(mutedDeltaCell(win, null)).toEqual({ text: '-', tone: 'muted' });
  });
});

describe('togetherView', () => {
  it('says what is missing when nothing was decided', () => {
    const view = togetherView(scopeOf(times(2, { who: ['ann', 'bo'], won: null })));
    expect(view.empty).toMatch(/Try a longer range or another mode/);
    expect(view.rows).toEqual([]);
    expect(hasDigit(view.title)).toBe(false);
    expect(view.notes).not.toContain(CAVEAT);
  });

  it('names no best size below the minimum, and draws those sizes gray', () => {
    const view = togetherView(
      scopeOf([...times(2, { who: ['ann', 'bo'], won: 1 }), ...times(4, { who: ['ann'], won: 0 })])
    );
    expect(view.title).toBe('Too few games at most stack sizes to call yet');
    expect(tones(view)).toEqual(['context', 'context']);
    expect(view.legend).toEqual([]);
    expect(view.notes).toContain('Every bar is gray: under 5 games: too few to trust.');
    expect(view.notes).toContain('Best size skips groups with under 5 games.');
    expect(view.notes).toContain(CAVEAT);
  });

  it('states the best size with its numbers', () => {
    const view = togetherView(
      scopeOf([
        ...times(7, { who: ['ann', 'bo'], won: 1 }),
        ...times(3, { who: ['ann', 'bo'], won: 0 }),
        ...times(3, { who: ['ann'], won: 1 }),
        ...times(7, { who: ['bo'], won: 0 })
      ])
    );
    expect(view.title).toBe('This stack wins most often as a duo: 70% over 10 games');
    expect(view.words).toEqual(['Solo: 30% over 10 games', 'Duo: 70% over 10 games']);
    expect(view.body).toEqual([]);
    expect(view.reference).toEqual({ value: 50, label: 'Overall 50%' });
    expect(tones(view)).toEqual(['measure', 'measure']);
    expect(view.legend).toEqual([]);
    expect(view.max).toBe(100);
  });

  it('calls a small spread flat and a shared best a tie', () => {
    const flat = togetherView(
      scopeOf([
        ...times(5, { who: ['ann', 'bo'], won: 1 }),
        ...times(5, { who: ['ann', 'bo'], won: 0 }),
        ...times(11, { who: ['ann'], won: 1 }),
        ...times(9, { who: ['ann'], won: 0 })
      ])
    );
    expect(flat.title).toBe("This stack's win rate barely changes with stack size: 50% to 55%");

    const tied = togetherView(
      scopeOf(
        [
          ...times(3, { who: ['ann', 'bo'], won: 1 }),
          ...times(2, { who: ['ann', 'bo'], won: 0 }),
          ...times(3, { who: ['ann', 'bo', 'cy'], won: 1 }),
          ...times(2, { who: ['ann', 'bo', 'cy'], won: 0 }),
          ...times(1, { who: ['cy'], won: 1 }),
          ...times(9, { who: ['cy'], won: 0 })
        ],
        ['ann', 'bo', 'cy']
      )
    );
    expect(tied.title).toBe("2 stack sizes share this stack's best win rate: 60%");
  });

  it('keys the colours only when blue and gray are both on the chart', () => {
    const view = togetherView(
      scopeOf([...times(6, { who: ['ann', 'bo'], won: 1 }), ...times(2, { who: ['ann'], won: 0 })])
    );
    expect(tones(view)).toEqual(['context', 'measure']);
    expect(view.legend.map((l) => l.tone)).toEqual(['measure', 'context']);
  });
});

describe('duosView', () => {
  const trio = ['ann', 'bo', 'cy'];

  it('ranks no pair below the minimum', () => {
    const view = duosView(
      scopeOf([...times(4, { who: ['ann', 'bo'], won: 1 }), ...times(1, { who: ['bo', 'cy'], won: 0 })], trio)
    );
    expect(view.title).toBe('No pair has enough games together to rank yet');
    expect(view.body).toEqual(['No pair has 5 games together yet.']);
    expect(view.words).toEqual([]);
    expect(tones(view)).toEqual(['context', 'context']);
    // The change is kept visible but verdict-free.
    expect(view.rows[0].cols?.[0]).toMatchObject({ tone: 'muted' });
  });

  it('states a duo on its own, with no average pair to beat', () => {
    const view = duosView(
      scopeOf([...times(6, { who: ['ann', 'bo'], won: 1 }), ...times(2, { who: ['ann', 'bo'], won: 0 })])
    );
    expect(view.title).toBe('Ann + Bo win 75% of their games together, over 8 games');
    expect(view.words).toEqual(['Ann + Bo: 75% together over 8 games']);
    expect(view.columns).toEqual(['Games']);
    expect(view.rows[0].cols).toEqual(['8']);
    expect(view.reference).toBeUndefined();
    expect(view.notes.join(' ')).not.toContain('average pair');
  });

  it('names the best pair with its numbers, against the average pair', () => {
    const view = duosView(
      scopeOf(
        [
          ...times(8, { who: ['ann', 'bo'], won: 1 }),
          ...times(2, { who: ['ann', 'bo'], won: 0 }),
          ...times(2, { who: ['ann', 'cy'], won: 1 }),
          ...times(8, { who: ['ann', 'cy'], won: 0 }),
          ...times(2, { who: ['bo', 'cy'], won: 1 })
        ],
        trio
      )
    );
    expect(view.title).toBe('Ann + Bo win the most together: 80% over 10 games');
    expect(view.words[0]).toBe('Ann + Bo: 80% together (▲ +25 pts vs the average pair) over 10 games');
    expect(view.words[1]).toBe('Ann + Cy: 20% together (▼ -35 pts vs the average pair) over 10 games');
    expect(view.words).toHaveLength(2);
    expect(view.notes).toContain(
      'The average pair wins 55% of its Competitive games together; each pair is compared with that.'
    );
    expect(view.notes).toContain('Top pairs skip pairs with under 5 games together.');
    // Best first; the two-game pair is gray with an uncoloured change.
    expect(view.rows.map((r) => r.label)).toEqual(['Bo + Cy', 'Ann + Bo', 'Ann + Cy']);
    expect(tones(view)).toEqual(['context', 'measure', 'measure']);
    expect(view.rows[0].cols?.[0]).toEqual({ text: '+45 pts', tone: 'muted' });
    expect(view.rows[1].cols?.[0]).toEqual({ text: '▲ +25 pts', tone: 'good' });
    expect(view.reference?.label).toBe('Average pair 55%');
  });

  it('calls pairs level at the top tied', () => {
    const view = duosView(
      scopeOf(
        [
          ...times(3, { who: ['ann', 'bo'], won: 1 }),
          ...times(2, { who: ['ann', 'bo'], won: 0 }),
          ...times(3, { who: ['ann', 'cy'], won: 1 }),
          ...times(2, { who: ['ann', 'cy'], won: 0 })
        ],
        trio
      )
    );
    expect(view.title).toBe('2 pairs are tied at the top together at 60%');
  });

  it('says what is missing with no games together', () => {
    const view = duosView(scopeOf([...times(3, { who: ['ann'] }), ...times(3, { who: ['bo'] })]));
    expect(view.empty).toBeDefined();
    expect(view.title).toBe('No Competitive games together for any pair in this stack');
  });
});

describe('compareView', () => {
  const solo = (who: string, n: number, score: number) =>
    times(n, { who: [who], score: { [who]: score } });

  it('is unavailable when no member has both sides', () => {
    const view = compareView(scopeOf(times(6, { who: ['ann', 'bo'] })), 'acs');
    expect(view.title).toBe('Not enough to compare ACS with and without the stack');
    expect(view.empty).toMatch(/stack games and games away from the stack/);
  });

  it('is insufficient, not flat, when every member is under the minimum on a side', () => {
    const view = compareView(
      scopeOf([
        ...times(6, { who: ['ann', 'bo'], score: { ann: 6000, bo: 4000 } }),
        ...solo('ann', 2, 2000),
        ...solo('bo', 2, 4000)
      ]),
      'acs'
    );
    expect(view.title).toBe('Not enough games on both sides to call ACS yet');
    expect(view.words[0]).toBe(
      'Ann: 300 with the stack, 100 without (too few games to call) - 6 games with, 2 without'
    );
    expect(tones(view)).toEqual(['context', 'context', 'context', 'context']);
    expect(view.legend).toEqual([]);
    // One measured game cannot read as a rise: no arrow, no colour.
    expect(view.rows[1].cols?.[0]).toEqual({ text: '+200', tone: 'muted' });
  });

  it('is flat when eligible members do not move', () => {
    const view = compareView(
      scopeOf([...times(5, { who: ['ann', 'bo'] }), ...solo('ann', 5, 4000), ...solo('bo', 5, 4000)]),
      'acs'
    );
    expect(view.title).toBe("Nobody's ACS changes much with the stack");
    expect(view.words[0]).toBe('Ann: 200 with the stack, 200 without (same) - 5 games with, 5 without');
  });

  it('names the biggest mover with both numbers', () => {
    const view = compareView(
      scopeOf([
        ...times(5, { who: ['ann', 'bo'], score: { ann: 5000, bo: 3600 } }),
        ...solo('ann', 5, 4000),
        ...solo('bo', 5, 4000)
      ]),
      'acs'
    );
    expect(view.title).toBe("Ann's ACS rises most with the stack: 250 with, 200 without");
    expect(view.words[1]).toBe('Bo: 180 with the stack, 200 without (▼ -20) - 5 games with, 5 without');
    expect(view.rows.map((r) => r.label)).toEqual([
      'Ann', 'With the stack', 'Without the stack', 'Bo', 'With the stack', 'Without the stack'
    ]);
    expect(tones(view)).toEqual(['measure', 'context', 'measure', 'context']);
    expect(view.rows[1].cols).toEqual([{ text: '▲ +50', tone: 'good' }, '5']);
    expect(view.rows[4].cols).toEqual([{ text: '▼ -20', tone: 'bad' }, '5']);
    expect(view.legend.map((l) => l.label)).toEqual(['With the stack', 'Without the stack']);
  });

  it('names a member with one side missing instead of reading a zero', () => {
    const view = compareView(
      scopeOf([...times(5, { who: ['ann', 'bo'] }), ...solo('ann', 5, 4000)]),
      'acs'
    );
    expect(view.notes).toContain('Bo has no Competitive games without the stack with ACS in this range.');
    expect(view.rows.filter((r) => r.heading).map((r) => r.label)).toEqual(['Ann']);
  });
});

describe('impactView', () => {
  it('counts measured wins and losses per member when there are too few', () => {
    const view = impactView(
      scopeOf([...times(6, { who: ['ann', 'bo'], won: 1 }), ...times(2, { who: ['ann', 'bo'], won: 0 })]),
      'acs'
    );
    expect(view.title).toBe('Not enough measured Competitive stack games to compare');
    expect(view.empty).toBe(
      'The most any member has is 6 measured stack wins and 2 measured stack losses, ' +
        'and each member needs 5 of each with ACS. Try a longer range or another mode.'
    );
  });

  it('says a constant stat separates nothing', () => {
    const view = impactView(
      scopeOf([...times(5, { who: ['ann', 'bo'], won: 1 }), ...times(5, { who: ['ann', 'bo'], won: 0 })]),
      'acs'
    );
    expect(view.title).toBe("Each member's ACS is the same in stack wins and losses");
    expect(view.empty).toMatch(/nothing to separate/);
  });

  it('leaves win rate out of the stats on offer', () => {
    expect(statsFor('impact')).not.toContain('win');
    expect(statsFor('compare')).toContain('win');
  });

  const spread = (won: 0 | 1, scores: number[], bo = 4000): Game[] =>
    scores.map((score) => ({ who: ['ann', 'bo'], won, score: { ann: score, bo } }));

  it('headlines the clearest member with the pooled numbers', () => {
    const view = impactView(
      scopeOf([
        ...spread(1, [5000, 5200, 4800, 5100, 4900]),
        ...spread(0, [3000, 3200, 2800, 3100, 2900])
      ]),
      'acs'
    );
    expect(view.title).toBe("The stack wins most when Ann's ACS is high: 250 in stack wins, 150 in losses");
    expect(view.words).toEqual(['Ann: 250 in stack wins, 150 in losses (big difference)']);
    expect(view.notes).toContain('Not enough stack wins and losses yet for: Bo.');
    expect(view.rows[0]).toMatchObject({ label: 'Ann', tone: 'measure', display: '+100', cols: ['250', '150', '5 / 5'] });
    expect(view.legend).toEqual([]);
    expect(view.reference).toEqual({ value: 0.8, label: 'A big gap starts here' });
  });

  it('uses red only for higher in losses', () => {
    const view = impactView(
      scopeOf([
        ...spread(1, [3000, 3200, 2800, 3100, 2900]),
        ...spread(0, [5000, 5200, 4800, 5100, 4900])
      ]),
      'acs'
    );
    expect(view.title).toMatch(/^The stack wins most when Ann's ACS is low: /);
    expect(tones(view)).toEqual(['neg']);
    expect(view.legend).toEqual([{ tone: 'neg', label: 'Higher in stack losses' }]);
    expect(view.reference).toBeUndefined();
  });

  it('labels complete separation in words and keeps it out of the scale', () => {
    const view = impactView(
      scopeOf([...spread(1, [5000, 5000, 5000, 5000, 5000]), ...spread(0, [3000, 3000, 3000, 3000, 3000])]),
      'acs'
    );
    expect(view.title).toBe(
      "Ann's ACS completely separates stack wins from losses: 250 in stack wins, 150 in losses"
    );
    expect(view.rows[0]).toMatchObject({ value: null, note: 'Completely separates' });
  });

  it('claims no direction for a mixed signal', () => {
    // Four short strong wins and one long weak one: per game Ann scores more
    // in wins, pooled over every round she scores less.
    const wins: Game[] = [
      ...times(4, { who: ['ann', 'bo'], won: 1, rounds: 10, score: { ann: 3000, bo: 2000 } }),
      { who: ['ann', 'bo'], won: 1, rounds: 100, score: { ann: 10000, bo: 20000 } }
    ];
    const view = impactView(scopeOf([...wins, ...spread(0, [4000, 4100, 3900, 4050, 3950])]), 'acs');
    expect(view.title).toBe("No one's ACS cleanly separates stack wins from losses");
    expect(view.rows[0]).toMatchObject({ label: 'Ann (mixed)', tone: 'context', display: '' });
    expect(view.words[0]).toMatch(/\(mixed signal\)$/);
    expect(view.notes.some((n) => n.startsWith('Mixed signal:'))).toBe(true);
    expect(view.legend).toEqual([{ tone: 'context', label: 'Mixed or about the same' }]);
  });
});

describe('mapsView', () => {
  const on = (map: string, wins: number, losses: number): Game[] => [
    ...times(wins, { who: ['ann', 'bo'], won: 1, map }),
    ...times(losses, { who: ['ann', 'bo'], won: 0, map })
  ];

  it('ranks nothing with fewer than two maps at the minimum', () => {
    const view = mapsView(scopeOf([...on('Ascent', 3, 1), ...on('Bind', 1, 1)]));
    expect(view.title).toBe('Not enough stack games per map to rank them yet');
    expect(view.body).toEqual(['Overall: 67% across 6 stack games']);
    expect(tones(view)).toEqual(['measure', 'context']);
    expect(view.legend).toHaveLength(2);
  });

  it('names the best and worst map with their numbers', () => {
    const view = mapsView(scopeOf([...on('Ascent', 3, 1), ...on('Bind', 1, 3), ...on('Haven', 2, 0)]));
    expect(view.title).toBe("This stack's best map is Ascent at 75%, worst Bind at 25%");
    expect(view.body).toEqual([
      'Overall: 60% across 10 stack games',
      'Best: Ascent 75% (4 games)',
      'Worst: Bind 25% (4 games)'
    ]);
    expect(view.notes).toContain('Best and worst skip maps with under 3 stack games.');
    // Haven's two wins are drawn first but gray, and never named best.
    expect(view.rows[0]).toMatchObject({ label: 'Haven', tone: 'context' });
  });

  it('calls ties ties', () => {
    const tied = mapsView(scopeOf([...on('Ascent', 3, 1), ...on('Bind', 3, 1), ...on('Haven', 1, 3)]));
    expect(tied.title).toBe("This stack's best or worst maps are tied");
    const same = mapsView(scopeOf([...on('Ascent', 2, 2), ...on('Bind', 2, 2)]));
    expect(same.title).toBe('This stack wins at the same rate on every map: 50%');
  });
});

describe('trendView', () => {
  const stackGames = (scores: number[], bo = 4000): Game[] =>
    scores.map((score) => ({ who: ['ann', 'bo'], score: { ann: score, bo } }));

  it('says what is missing with no stack games', () => {
    const view = trendView(scopeOf([...times(3, { who: ['ann'] }), ...times(3, { who: ['bo'] })]), 'acs');
    expect(view.empty).toBeDefined();
    expect(view.series).toEqual([]);
  });

  it('draws a ninth member gray instead of repeating a colour, and says so', () => {
    const big: StackMember[] = 'abcdefghi'.split('').map((c) => ({ id: c, name: c.toUpperCase(), accounts: [{ key: `${c}.0` }] }));
    const ids = big.map((m) => m.id);
    const view = trendView(scopeOf(times(6, { who: ids }), ids, big), 'acs');
    const colours = view.series.map((series) => series.color);
    expect(colours.slice(0, 8)).toEqual(Array.from({ length: 8 }, (_, i) => `var(--s${i + 1})`));
    expect(colours[8]).toBe('var(--context)');
    expect(view.notes).toContain('There are eight line colours, so I is drawn gray; the table below names every line.');
  });

  it('ranks nobody on a handful of games, and draws their lines gray', () => {
    const view = trendView(scopeOf(stackGames([5000, 3000, 4000])), 'acs');
    expect(view.title).toBe('Not enough stack games to rank ACS yet');
    expect(view.series.map((s) => s.color)).toEqual(['var(--context)', 'var(--context)']);
    expect(view.summary.rows.map((r) => r.tone)).toEqual(['context', 'context']);
    expect(view.notes.some((n) => n.startsWith('Gray lines have under 5 stack games'))).toBe(true);
    expect(view.words[0]).toBe('Ann: 200 over 3 stack games');
  });

  it('names a leader only with enough stack games, and no rise without a window', () => {
    const view = trendView(scopeOf(stackGames([2000, 6000, 5000, 5000, 5000, 5000])), 'acs');
    expect(view.title).toBe('Ann leads the stack on ACS: 233 over 6 stack games');
    expect(view.summary.columns).toEqual(['Recent', 'Vs before', 'Stack games']);
    expect(view.summary.rows[0].cols).toEqual([{ text: '-', tone: 'muted' }, { text: '-', tone: 'muted' }, '6']);
    expect(view.series[0].color).toBe('var(--s1)');
    expect(view.series[1].color).toBe('var(--s2)');
  });

  it('says who has the lowest of a stat where lower is better', () => {
    const dies = (first_deaths: number) => ({ has_rich: 1, first_deaths });
    const view = trendView(scopeOf(times(6, { who: ['ann', 'bo'], extra: { ann: dies(4), bo: dies(1) } })), 'fdr');
    expect(view.title).toBe('Bo has the lowest First death % with the stack: 5.0% over 6 stack games');
  });

  it('calls level leaders level', () => {
    const view = trendView(scopeOf(stackGames([4000, 4000, 4000, 4000, 4000, 4000])), 'acs');
    expect(view.title).toBe('Members are level at the top on ACS with the stack');
  });

  it('calls a rise from the recent window, with both numbers', () => {
    const view = trendView(
      scopeOf(stackGames([4000, 4000, 4000, 4000, 4000, 5000, 5000, 5000, 5000, 5000])),
      'acs'
    );
    expect(view.title).toBe(
      "Ann's ACS is rising most with the stack: 250 over the last 5 stack games, 200 in the 5 before"
    );
    expect(view.words[0]).toBe(
      'Ann: 225 over 10 stack games. ▲ +50: last 5 stack games 250 vs 200 in the 5 before'
    );
    expect(view.words[1]).toBe(
      'Bo: 200 over 10 stack games. Flat: last 5 stack games match the 5 before (200)'
    );
    expect(view.summary.columns).toEqual(['Last 5 games', 'Vs 5 before', 'Stack games']);
    expect(view.summary.rows[0].cols).toEqual(['250', { text: '▲ +50', tone: 'good' }, '10']);
    expect(view.summary.rows[1].cols).toEqual(['200', { text: 'Same', tone: 'muted' }, '10']);
    expect(view.table.members).toEqual(['Ann', 'Bo']);
    expect(view.table.weeks.length).toBeGreaterThan(0);
  });

  it('says nobody moved when the windows are flat, and ties equal moves', () => {
    const flat = trendView(scopeOf(stackGames(Array(10).fill(4000))), 'acs');
    expect(flat.title).toBe("Nobody's ACS has moved much with the stack");
    const games: Game[] = Array.from({ length: 10 }, (_, i) => ({
      who: ['ann', 'bo'],
      score: { ann: i < 5 ? 4000 : 5000, bo: i < 5 ? 5000 : 4000 }
    }));
    expect(trendView(scopeOf(games), 'acs').title).toBe("Several members' ACS moved the same with the stack");
  });
});

describe('pending analysis', () => {
  it('counts each unanalysed game once, and only for round-analysis stats', () => {
    const scope = scopeOf([
      ...times(3, { who: ['ann', 'bo'] }),
      { who: ['ann', 'bo'], extra: { ann: { has_rich: 1 }, bo: { has_rich: 1 } } }
    ]);
    expect(pendingGames(scope, 'acs')).toBe(0);
    expect(pendingGames(scope, 'kast')).toBe(3);
    const view = compareView(scope, 'kast');
    expect(view.notes[0]).toMatch(/^3 games here have no round analysis yet/);
  });
});

// ---------------------------------------------------------------------------
// Formations
// ---------------------------------------------------------------------------

const summary = (wins: number, rounds: number, games: number): FormationSummary => ({
  rounds,
  observed: rounds,
  wins,
  games,
  median_seconds: 12,
  within_15s: rounds,
  rate: rounds ? (100 * wins) / rounds : null
});

const setupRow = (
  side: 'attack' | 'defense',
  label: string,
  wins: number,
  rounds: number,
  sufficient: boolean
): SetupRow => ({
  ...summary(wins, rounds, sufficient ? 6 : 2),
  side,
  label,
  share: 0.5,
  common_split: 'A 3 · B 2',
  common_share: 0.4,
  coverage: 0.8,
  sufficient,
  interval: sufficient ? [40.2, 61.7] : null
});

const formationScope = {
  groups: [] as FormationGroup[],
  facts: [] as FormationFact[],
  total: 200,
  classified: 160,
  exclusions: { 'not-analysed': 30, 'late-snapshot': 10, 'stale-analysis': 0 },
  coverage: {},
  coverage_all: 0.8,
  presence: [2],
  median_seconds: 11.6,
  within_15s: 120
};

describe('setupsView', () => {
  const scope = scopeOf(times(3, { who: ['ann', 'bo'] }));
  const result = (rows: SetupRow[]): SetupFormations => ({ ...formationScope, rows });

  it('puts numbers in the title only above the evidence gates', () => {
    const rows = [
      setupRow('attack', 'All 5 together', 22, 40, true),
      setupRow('attack', 'Split 3-2', 18, 40, true),
      setupRow('attack', '4 together + possible lurk', 9, 10, false),
      setupRow('defense', 'Stacked on one site', 30, 40, true)
    ];
    expect(setupsTitle(rows)).toBe('Attack rounds won: 55% with all 5 together, 45% split 3-2');
    expect(setupsTitle(rows.filter((r) => r.side === 'defense'))).toBe(
      'Defense rounds won: 75% stacked on one site'
    );
    expect(setupsTitle(rows.filter((r) => !r.sufficient))).toBe(
      'Team shape at first contact: not enough rounds to compare yet'
    );
  });

  it('draws attack above defense, gray below the gates, with the scope in words', () => {
    const view = setupsView(
      scope,
      result([
        setupRow('defense', 'Stacked on one site', 30, 40, true),
        setupRow('attack', 'All 5 together', 22, 40, true),
        setupRow('attack', '4 together + possible lurk', 9, 10, false)
      ]),
      { side: 'all', presence: 'shared', pending: 2 }
    );
    expect(view.rows.map((r) => r.label)).toEqual([
      'Attack', 'All 5 together', '4 together + possible lurk', 'Defense', 'Stacked on one site'
    ]);
    expect(tones(view)).toEqual(['measure', 'context', 'measure']);
    expect(view.legend.map((l) => l.label)).toEqual(['Enough rounds to compare', 'Limited data: counts only']);
    expect(view.body[0]).toBe(
      "All five teammates' positions, in games where at least two selected members played on the same team."
    );
    expect(view.body[1]).toBe(
      "Classified 160/200 team-rounds (80%). Each snapshot is the round's first kill, before any plant: " +
        'median 12s in, 75% within 15s.'
    );
    expect(view.body).toHaveLength(2);
    expect(view.words[0]).toBe(
      'Attack, All 5 together: 55% won (22/40 rounds, 6 games, plausible range 40-62%), 50% of attack rounds; ' +
        'most often A 3, B 2 (40%)'
    );
    expect(view.words[1]).toMatch(/ - limited data$/);
    expect(view.columns).toEqual(['Rounds won', 'Games', 'Share', 'Range']);
    expect(view.rows[1]).toMatchObject({ display: '55%', cols: ['22/40', '6', '50%', '40-62%'] });
    expect(plain(view.rows[1].detail)).toBe('Most often A 3, B 2 (40%)');
    // No plausible range below the gates.
    expect(view.rows[2].cols).toEqual(['9/10', '2', '50%', '']);
    expect(view.notes).toContain(
      'Gray rows: under 30 decided rounds or 5 games, or under 60% of team-rounds classified. ' +
        'They show counts only, never a comparison.'
    );
    expect(view.notes).toContain(
      'Not classified (a round can have several reasons): late snapshot: 10, not analysed: 30.'
    );
    expect(view.notes.some((n) => n.startsWith('2 games here have no position analysis yet'))).toBe(true);
    expect(view.notes.some((n) => n.startsWith('Association only.'))).toBe(true);
  });

  it('filters by side, and says what is missing with no rows', () => {
    const rows = [setupRow('attack', 'All 5 together', 22, 40, true)];
    const view = setupsView(scope, result(rows), { side: 'defense', presence: 'all' });
    expect(view.empty).toMatch(/^No classified rounds for these filters yet/);
    expect(view.rows).toEqual([]);
    expect(hasDigit(view.title)).toBe(false);
    expect(view.body[0]).toMatch(/where all selected members played/);
  });

  it('shows no key when every row is limited', () => {
    const view = setupsView(scope, result([setupRow('attack', 'Spread out', 3, 8, false)]), {
      side: 'all',
      presence: 'shared'
    });
    expect(view.legend).toEqual([]);
    expect(view.columns).toEqual(['Rounds won', 'Games', 'Share']);
    expect(hasDigit(view.title)).toBe(false);
  });
});

describe('lurkView', () => {
  const scope = scopeOf(times(3, { who: ['ann', 'bo'] }));
  const lurkRow = (
    member: string,
    lurk: [wins: number, rounds: number],
    other: [wins: number, rounds: number],
    sufficient: boolean
  ): LurkRow => {
    const c = summary(lurk[0], lurk[1], 6);
    const o = summary(other[0], other[1], 8);
    const attack = c.observed + o.observed;
    return {
      ...c,
      member,
      other: o,
      attack_rounds: attack,
      share: attack ? c.observed / attack : 0,
      delta: c.rate !== null && o.rate !== null ? c.rate - o.rate : null,
      coverage: 0.8,
      sufficient,
      interval: null
    };
  };
  const result = (rows: LurkRow[]): LurkFormations => ({ ...formationScope, rows });

  it('headlines the most frequent possible lurk that meets the gates', () => {
    const rows = [lurkRow('bo', [3, 5], [20, 45], false), lurkRow('ann', [15, 25], [30, 75], true)];
    expect(lurkTitle(rows, scope.names)).toBe(
      'Attack rounds won: 60% when Ann was the possible lurk, 40% otherwise'
    );
    expect(lurkTitle(rows.slice(0, 1), scope.names)).toBe(
      'Possible lurks on attack: not enough rounds to compare yet'
    );
  });

  it('pairs each member with their own other attack rounds', () => {
    const view = lurkView(
      scope,
      result([lurkRow('ann', [15, 25], [30, 75], true), lurkRow('bo', [3, 5], [20, 45], false)]),
      { presence: 'shared' }
    );
    expect(view.rows.map((r) => r.label)).toEqual([
      'Ann', 'As the possible lurk', 'Their other attack rounds',
      'Bo', 'As the possible lurk', 'Their other attack rounds'
    ]);
    expect(tones(view)).toEqual(['measure', 'context', 'context', 'context']);
    expect(plain(view.rows[1].detail)).toBe('15/25 rounds, 6 games');
    expect(plain(view.rows[4].detail)).toBe('Limited data: 3/5 rounds, 6 games');
    expect(view.rows[1]).toMatchObject({
      display: '60%',
      cols: [{ text: '▲ +20 pts', tone: 'good' }, '25% of 100']
    });
    // Below the gates: counts and an uncoloured change, never a verdict.
    expect(view.rows[4]).toMatchObject({
      cols: [{ text: '+16 pts', tone: 'muted' }, '10% of 50']
    });
    expect(view.body).toHaveLength(2);
    expect(view.words[0]).toBe(
      'Ann: possible lurk in 25/100 attack rounds (25%); the team won 60% of those (15/25, 6 games), ' +
        'against 40% of their other attack rounds (30/75, 8 games).'
    );
    expect(view.words[1]).toMatch(/ - limited data\.$/);
    expect(view.legend.map((l) => l.tone)).toEqual(['measure', 'context']);
  });

  it('says never for a member who was never the possible lurk', () => {
    const view = lurkView(scope, result([lurkRow('ann', [0, 0], [30, 60], false)]), { presence: 'shared' });
    expect(view.words[0]).toBe(
      'Ann: never the possible lurk in 60 attack rounds; the team won 50% of them (30/60, 8 games) - limited data.'
    );
    expect(view.rows[1].display).toBe('Never the possible lurk');
    expect(view.legend).toEqual([]);
    expect(hasDigit(view.title)).toBe(false);
  });

  it('says what is missing with no rows', () => {
    const view = lurkView(scope, result([]), { presence: 'shared' });
    expect(view.empty).toMatch(/^No classified rounds for these filters yet/);
  });
});

describe('unanalysedGames', () => {
  const group = (match_id: string): FormationGroup => ({ match_id, team: 'red', members: new Map() });
  const fact = (match_id: string, rules_version: string): FormationFact => ({
    match_id,
    team: 'red',
    round_index: 0,
    side: 'attack',
    map: 'Ascent',
    won: true,
    snapshot_ms: 1000,
    eligible: true,
    excluded: [],
    rules_version,
    geometry_hash: 'g1'
  });

  it('counts shared games with no facts under the current rules and geometry', () => {
    const groups = [group('a'), group('b'), group('c')];
    const facts = [fact('a', 'r2'), fact('b', 'r1')];
    expect(unanalysedGames(groups, facts, 'r2', 'g1')).toBe(2);
    expect(unanalysedGames(groups, facts, 'r2', 'other')).toBe(3);
  });
});

describe('wording', () => {
  it('never uses an em dash', () => {
    const scope = scopeOf([
      ...times(6, { who: ['ann', 'bo'], won: 1 }),
      ...times(6, { who: ['ann', 'bo'], won: 0, map: 'Bind' }),
      ...times(5, { who: ['ann'] }),
      ...times(5, { who: ['bo'] })
    ]);
    const views = [
      togetherView(scope),
      duosView(scope),
      compareView(scope, 'acs'),
      impactView(scope, 'kd'),
      mapsView(scope),
      trendView(scope, 'acs')
    ];
    for (const view of views) {
      const text = [view.title, view.subtitle, view.empty ?? '', ...view.body, ...view.words, ...view.notes].join(' ');
      expect(text).not.toContain(String.fromCharCode(0x2014));
    }
  });
});
