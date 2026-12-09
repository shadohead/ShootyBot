<script lang="ts">
  import type { MatchRow } from '#lib/data.js';
  import { dateText } from '#lib/format.js';
  import { modeName } from '#lib/squad.js';
  import { STATS, accumulate, formatValue, type StatKey, type TimedRow } from '#lib/stats/index.js';

  let {
    rows,
    timeZone,
    page,
    onpage
  }: {
    /** Newest first. */
    rows: (TimedRow & MatchRow)[];
    timeZone: string;
    page: number;
    onpage: (page: number) => void;
  } = $props();

  const SIZE = 25;
  const pages = $derived(Math.max(1, Math.ceil(rows.length / SIZE)));
  const current = $derived(Math.min(Math.max(1, page), pages));
  const shown = $derived(rows.slice((current - 1) * SIZE, current * SIZE));
  const one = (key: StatKey, row: TimedRow) => formatValue(STATS[key], STATS[key].compute(accumulate([row])));
  const result = (won: number | null | undefined) => (won == null ? '-' : won ? 'Won' : 'Lost');
</script>

<div class="scroll">
  <table class="num">
    <caption class="visually-hidden">Every game in range, newest first</caption>
    <thead>
      <tr>
        <th scope="col" class="left">Date</th>
        <th scope="col" class="left">Mode</th>
        <th scope="col" class="left">Map</th>
        <th scope="col" class="left">Agent</th>
        <th scope="col" class="left">Result</th>
        <th scope="col">K / D / A</th>
        <th scope="col">ACS</th>
        <th scope="col">ADR</th>
        <th scope="col">Headshots</th>
        <th scope="col">KAST</th>
        <th scope="col">First bloods</th>
        <th scope="col">First deaths</th>
      </tr>
    </thead>
    <tbody>
      {#each shown as row (`${row.match_id}|${row.puuid}`)}
        <tr>
          <td class="left">{dateText(new Date(row._t).toISOString(), timeZone, true)}</td>
          <td class="left">{row.mode ? modeName(row.mode) : '-'}</td>
          <td class="left">{row.map ?? '-'}</td>
          <td class="left">{row.agent ?? '-'}</td>
          <td class="left result" class:won={row.won === 1} class:lost={row.won === 0}>{result(row.won)}</td>
          <td>{row.kills ?? 0} / {row.deaths ?? 0} / {row.assists ?? 0}</td>
          <td>{one('acs', row)}</td>
          <td>{one('adr', row)}</td>
          <td>{one('hs', row)}</td>
          <td>{one('kast', row)}</td>
          <td>{row.has_rich ? (row.first_bloods ?? 0) : '-'}</td>
          <td>{row.has_rich ? (row.first_deaths ?? 0) : '-'}</td>
        </tr>
      {/each}
    </tbody>
  </table>
</div>
{#if pages > 1}
  <nav class="pages small" aria-label="Pages of games">
    <button type="button" disabled={current <= 1} onclick={() => onpage(current - 1)}>Newer</button>
    <span class="muted num">Page {current} of {pages}</span>
    <button type="button" disabled={current >= pages} onclick={() => onpage(current + 1)}>Older</button>
  </nav>
{/if}

<style>
  .scroll { overflow-x: auto; }
  table { border-collapse: collapse; width: 100%; }
  th, td { padding: 0.45rem 0.8rem; text-align: right; white-space: nowrap; border-bottom: 1px solid var(--rule); }
  thead th { font-size: var(--step--1); font-weight: 500; color: var(--ink-2); background: var(--surface-2); }
  .left { text-align: left; }
  .result { font-weight: 600; color: var(--ink-2); }
  .result.won { color: var(--good-ink); }
  .result.lost { color: var(--bad-ink); }
  tbody tr:hover > * { background: var(--surface-2); }
  .pages { display: flex; align-items: center; gap: 0.9rem; padding: 0.8rem 0.9rem 0; }
  button { font: inherit; background: none; border: 1px solid var(--rule-strong); border-radius: var(--radius); color: var(--ink); padding: 0.3rem 0.8rem; cursor: pointer; }
  button:disabled { color: var(--ink-3); cursor: default; border-color: var(--rule); }
  button:hover:not(:disabled) { border-color: var(--ink-2); }
</style>
