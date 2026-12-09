// Loading and scoping shared by every page.
import { loadPlayer, type MatchRow, type Meta } from '#lib/data.js';
import { MODES, modeLabel, RANGES, type Stat } from '#lib/stats/index.js';

/** "Now" is when the data was exported, so every visitor sees the same numbers. */
export function nowOf(meta: Meta): number {
  return Date.parse(meta.generated_at);
}

export async function loadRoster(meta: Meta): Promise<Map<string, MatchRow[]>> {
  const rows = await Promise.all(meta.members.map((m) => loadPlayer(m.id)));
  return new Map(meta.members.map((m, i) => [m.id, rows[i]]));
}

/** Modes that appear in the rows: the usual ones first, then any others by games. */
export function modesIn(rows: Iterable<{ mode?: string | null }>): string[] {
  const counts = new Map<string, number>();
  for (const row of rows) if (row.mode) counts.set(row.mode, (counts.get(row.mode) ?? 0) + 1);
  const known = Object.keys(MODES).filter((m) => counts.has(m));
  const others = [...counts.keys()]
    .filter((m) => !(m in MODES))
    .sort((a, b) => (counts.get(b) ?? 0) - (counts.get(a) ?? 0) || a.localeCompare(b));
  return [...known, ...others];
}

const MODE_NAMES: Record<string, string> = { premier: 'Premier', customgame: 'Custom game' };

/** A mode's display name, including modes the bot's cards never list. */
export function modeName(mode: string): string {
  return MODE_NAMES[mode] ?? modeLabel(mode);
}

export const RANGE_OPTIONS = Object.entries(RANGES).map(([value, [label]]) => ({
  value,
  label: value === 'all' ? label : `Last ${label}`
}));
export const RANGE_KEYS = Object.keys(RANGES);

export function rangeLabel(key: string): string {
  return (RANGES[key] ?? RANGES['30d'])[0];
}

/** A stat's name inside a sentence: "headshot %", but "K/D" and "ACS" keep their capitals. */
export function inline(stat: Stat): string {
  return /^[A-Z][a-z]/.test(stat.label) ? stat.label.charAt(0).toLowerCase() + stat.label.slice(1) : stat.label;
}

/** The bot describes stats to the player ("your hits"); the site describes a player to anyone. */
export function describe(stat: Stat): string {
  return stat.description
    .replace(/\byour team\b/g, 'the team')
    .replace(/\byou were\b/g, 'the player was')
    .replace(/\byour /g, '');
}
