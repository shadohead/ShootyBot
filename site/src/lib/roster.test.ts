import { describe, expect, it } from 'vitest';
import type { MemberMeta } from '#lib/data.js';
import { checkRequest, parseRiotId, requestUrl } from './roster.js';

const member = (id: string, name: string, riotId: string): MemberMeta => ({
  id,
  name,
  accounts: [{ key: `${id}.0`, riot_id: riotId, rank: null }],
  games: 0,
  round_games: 0,
  analysed_games: 0,
  first_game: null,
  last_game: null
});
const MEMBERS = [member('xpfc', 'xpfc', 'xpfc#NA1'), member('selecao', 'Seleção', 'Seleção#NA1')];

describe('parseRiotId', () => {
  it.each([
    ['Player#NA1', ['Player', 'NA1']],
    ['  spooky meme slam # kewk ', ['spooky meme slam', 'kewk']],
    ['Seleção#NA1', ['Seleção', 'NA1']],
    ['Foil#001', ['Foil', '001']]
  ])('accepts %s', (text, expected) => {
    expect(parseRiotId(text)).toEqual(expected);
  });

  it.each(['', 'Player', 'Player#', '#NA1', 'ab#NA1', `${'a'.repeat(17)}#NA1`, 'Player#N1', 'Player#NA123X', 'Player#N-1', 'Pla#yer#NA1', 'Play\ner#NA1'])(
    'rejects %j',
    (text) => {
      expect(parseRiotId(text)).toBeNull();
    }
  );
});

describe('checkRequest', () => {
  it('lets a new player through with a tidy name', () => {
    expect(checkRequest(MEMBERS, 'Lens#NA1', '  The   Lens ')).toEqual({ ok: true, riotId: 'Lens#NA1', name: 'The Lens' });
  });

  it('points at the member who already has the account', () => {
    const check = checkRequest(MEMBERS, 'XPFC#na1', '');
    expect(check.ok).toBe(false);
    if (!check.ok) {
      expect(check.problem).toBe('XPFC#na1 is already on the site.');
      expect(check.member?.id).toBe('xpfc');
    }
  });

  it('turns down a taken name, an empty ID and a long name', () => {
    expect(checkRequest(MEMBERS, 'Other#NA1', 'seleção')).toMatchObject({ ok: false });
    expect(checkRequest(MEMBERS, 'xpfc#EUW', '')).toMatchObject({ ok: false });
    expect(checkRequest(MEMBERS, '', '')).toEqual({ ok: false, problem: 'Enter a Riot ID, like Player#NA1.' });
    expect(checkRequest(MEMBERS, 'Lens#NA1', 'x'.repeat(33))).toMatchObject({ ok: false });
  });
});

describe('requestUrl', () => {
  it('fills the issue form by field id', () => {
    const url = new URL(requestUrl('owner/repo', 'spooky meme slam#kewk', 'Spooky'));
    expect(url.origin + url.pathname).toBe('https://github.com/owner/repo/issues/new');
    expect(Object.fromEntries(url.searchParams)).toEqual({
      template: 'add-player.yml',
      title: 'Add a player: spooky meme slam#kewk',
      riot_id: 'spooky meme slam#kewk',
      name: 'Spooky'
    });
    expect(new URL(requestUrl('o/r', 'Lens#NA1', '')).searchParams.has('name')).toBe(false);
  });
});
