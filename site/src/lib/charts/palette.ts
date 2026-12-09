// Categorical slots in their validated order (see app.css for the hexes).
// Colour follows the entity: a mode or a member keeps its slot whatever else
// is on the chart.
export const SERIES = ['--s1', '--s2', '--s3', '--s4', '--s5', '--s6', '--s7', '--s8'] as const;

const MODE_SLOT: Record<string, number> = {
  competitive: 0,
  deathmatch: 1,
  teamdeathmatch: 2,
  unrated: 3,
  swiftplay: 4,
  spikerush: 5,
  premier: 6
};

export function modeColor(mode: string): string {
  return `var(${SERIES[MODE_SLOT[mode] ?? 7]})`;
}

/** A member's colour from their roster position; at most eight are distinct. */
export function memberColor(rosterIndex: number): string {
  return `var(${SERIES[((rosterIndex % 8) + 8) % 8]})`;
}
