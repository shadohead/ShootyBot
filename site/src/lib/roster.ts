// Requests to add a player. The site is static and holds no Henrik key, so a
// request becomes a GitHub issue that the roster workflow checks and applies
// (.github/workflows/roster.yml). The rules here mirror site_roster.py so a
// typo is caught before GitHub opens.
import type { MemberMeta } from '#lib/data.js';

export const MAX_NAME = 32;
export const ISSUE_TEMPLATE = 'add-player.yml';

const CONTROL = /\p{C}/u;

/** [name, tag] of a well-formed Riot ID, else null. */
export function parseRiotId(text: string): [string, string] | null {
  const value = text.trim().normalize('NFC');
  const at = value.lastIndexOf('#');
  if (at < 0) return null;
  const name = value.slice(0, at).trim();
  const tag = value.slice(at + 1).trim();
  if (name.includes('#') || CONTROL.test(name)) return null;
  const length = (s: string) => [...s].length;
  if (length(name) < 3 || length(name) > 16) return null;
  if (length(tag) < 3 || length(tag) > 5 || !/^[\p{L}\p{N}]+$/u.test(tag)) return null;
  return [name, tag];
}

/** The member who already has this account, compared without case. */
export function memberWith(members: readonly MemberMeta[], name: string, tag: string): MemberMeta | null {
  const wanted = `${name}#${tag}`.toLowerCase();
  return members.find((m) => m.accounts.some((a) => a.riot_id.toLowerCase() === wanted)) ?? null;
}

export type Check =
  | { ok: true; riotId: string; name: string }
  | { ok: false; problem: string; member?: MemberMeta };

/** Whether a request can go to GitHub, and why not when it cannot. */
export function checkRequest(members: readonly MemberMeta[], riotId: string, shown: string): Check {
  const parsed = parseRiotId(riotId);
  if (!parsed) {
    return {
      ok: false,
      problem: riotId.trim()
        ? 'That does not look like a Riot ID. Use the in-game name, #, then the tag, like Player#NA1.'
        : 'Enter a Riot ID, like Player#NA1.'
    };
  }
  const name = shown.split(/\s+/).filter(Boolean).join(' ');
  if ([...name].length > MAX_NAME || CONTROL.test(name)) {
    return { ok: false, problem: `The name to show can be at most ${MAX_NAME} characters.` };
  }
  const existing = memberWith(members, parsed[0], parsed[1]);
  if (existing) return { ok: false, problem: `${parsed.join('#')} is already on the site.`, member: existing };
  const display = (name || parsed[0]).toLowerCase();
  const taken = members.find((m) => m.name.toLowerCase() === display);
  if (taken) {
    return {
      ok: false,
      problem: `The site already has a player called ${taken.name}. Give this one a different name to show.`
    };
  }
  return { ok: true, riotId: parsed.join('#'), name };
}

/** GitHub's new-issue page with the request filled in. */
export function requestUrl(repository: string, riotId: string, name: string): string {
  const query = new URLSearchParams({ template: ISSUE_TEMPLATE, title: `Add a player: ${riotId}`, riot_id: riotId });
  if (name) query.set('name', name);
  return `https://github.com/${repository}/issues/new?${query}`;
}
