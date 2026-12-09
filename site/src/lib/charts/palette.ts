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

/** The colour of a member's slot from {@link memberSlots}; null is context gray. */
export function memberColor(slot: number | null | undefined): string {
  return slot === null || slot === undefined || slot >= SERIES.length ? 'var(--context)' : `var(${SERIES[slot]})`;
}

/**
 * Each member's colour slot. A roster that fits the palette keeps one slot per
 * member, so a member's colour never changes with the selection. A bigger
 * roster colours the selected members in roster order, and a ninth selected
 * member onwards gets no slot (null) rather than a repeated hue.
 */
export function memberSlots(
  rosterIds: readonly string[],
  selected: readonly string[]
): Map<string, number | null> {
  if (rosterIds.length <= SERIES.length) return new Map(rosterIds.map((id, i) => [id, i]));
  const picked = new Set(selected);
  const slots = new Map<string, number | null>(rosterIds.map((id) => [id, null]));
  let next = 0;
  for (const id of rosterIds) {
    if (!picked.has(id)) continue;
    slots.set(id, next < SERIES.length ? next : null);
    next++;
  }
  return slots;
}
