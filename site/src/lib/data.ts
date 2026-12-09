// The site's data: static JSON written by site_export.py, read in the browser.
import { resolve } from '$app/paths';
import type { FormationFact, Row } from '#lib/stats/index.js';

export type Rank = { tier: string | null; rr: number | null; peak: string | null };

export type MemberMeta = {
  id: string;
  name: string;
  accounts: { key: string; riot_id: string; rank: Rank | null }[];
  games: number;
  round_games: number;
  analysed_games: number;
  first_game: string | null;
  last_game: string | null;
};

export type Meta = {
  schema: number;
  generated_at: string;
  timezone: string;
  region: string;
  /** 'owner/name' of the GitHub repository the site is built from, when known. */
  repository?: string | null;
  members: MemberMeta[];
  analysis: { analysis_version: number; rules_version: string; geometry_hash: string };
  sync: {
    unresolved: string[];
    failed: string[];
    analysed: number;
    analysis_failed: number;
    pending_analysis: number;
    requests: number;
    formation_rounds: number;
  };
};

/** Extra counters an analysed match carries beyond the trend row. */
export type MatchExtras = {
  multikills_2k: number | null;
  eco_rounds_won: number | null;
  eco_rounds_played: number | null;
  clutches_attempted: number[] | null;
  clutches_won: number[] | null;
  weapon_kills: Record<string, number> | null;
  plants: number | null;
  defuses: number | null;
  ninja_defuses: number | null;
  money_spent: number | null;
  loadout_value_total: number | null;
  rounds_with_economy: number | null;
  most_expensive_death: number | null;
  fastest_kill_ms: number | null;
  longest_kill_distance: number | null;
  friendly_fire_damage: number | null;
  friendly_fire_received: number | null;
  afk_rounds: number | null;
  ability_casts: number | null;
};

export type MatchRow = Row & MatchExtras;

type Columnar = { columns: string[] };

function decode<T>(columns: string[], rows: unknown[][]): T[] {
  return rows.map((values) => {
    const row: Record<string, unknown> = {};
    for (let i = 0; i < columns.length; i++) row[columns[i]] = values[i];
    return row as T;
  });
}

const dataUrl = (file: string) => `${resolve('/')}data/${file}`;

async function getJson<T>(file: string, fetcher: typeof fetch): Promise<T> {
  const response = await fetcher(dataUrl(file));
  if (!response.ok) throw new Error(`${file}: HTTP ${response.status}`);
  return (await response.json()) as T;
}

export function loadMeta(fetcher: typeof fetch = fetch): Promise<Meta> {
  return getJson<Meta>('meta.json', fetcher);
}

const players = new Map<string, Promise<MatchRow[]>>();

/** One member's matches across their accounts, oldest first. */
export function loadPlayer(id: string): Promise<MatchRow[]> {
  let pending = players.get(id);
  if (!pending) {
    pending = getJson<Columnar & { rows: unknown[][] }>(
      `players/${encodeURIComponent(id)}.json`,
      fetch
    ).then((file) => decode<MatchRow>(file.columns, file.rows));
    pending.catch(() => players.delete(id));
    players.set(id, pending);
  }
  return pending;
}

export type Formations = { rules_version: string; geometry_hash: string; facts: FormationFact[] };
let formations: Promise<Formations> | undefined;

/** Formation facts for games two or more members shared. */
export function loadFormations(): Promise<Formations> {
  if (!formations) {
    formations = getJson<Columnar & { rules_version: string; geometry_hash: string; facts: unknown[][] }>(
      'formations.json',
      fetch
    ).then((file) => ({
      rules_version: file.rules_version,
      geometry_hash: file.geometry_hash,
      facts: decode<FormationFact>(file.columns, file.facts)
    }));
    formations.catch(() => (formations = undefined));
  }
  return formations;
}
