<script lang="ts">
  // Trend with the stack: one weekly line per member, the recent window as a
  // bar list under it, and the weekly points as a table.
  import BarList from '#lib/charts/BarList.svelte';
  import ChartFrame from '#lib/charts/ChartFrame.svelte';
  import LineChart from '#lib/charts/LineChart.svelte';
  import { STATS, formatValue, type StatKey } from '#lib/stats/index.js';
  import type { TrendView } from '#lib/views/stack.js';
  import Words from './Words.svelte';

  let { view, stat }: { view: TrendView; stat: StatKey } = $props();

  const weekText = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' });
  const weekOf = (day: string) => weekText.format(Date.parse(`${day}T00:00:00Z`));
</script>

{#snippet summary()}
  <div class="summary">
    <BarList
      rows={view.summary.rows}
      columns={view.summary.columns}
      labelHeader="Member"
      valueHeader="{STATS[stat].label} in stack games"
      caption="Each member's {STATS[stat].label} over their stack games, and the latest games against the ones before"
    />
  </div>
  <Words body={view.body} words={view.words} />
{/snippet}

{#snippet weekly()}
  <div class="scroll">
    <table class="num">
      <caption class="visually-hidden">{view.caption}, with the games behind each week in brackets</caption>
      <thead>
        <tr>
          <th scope="col" class="week">Week of</th>
          {#each view.table.members as name (name)}<th scope="col">{name}</th>{/each}
        </tr>
      </thead>
      <tbody>
        {#each view.table.weeks as row (row.week)}
          <tr>
            <th scope="row" class="week">{weekOf(row.week)}</th>
            {#each row.cells as cell, i (i)}<td>{cell}</td>{/each}
          </tr>
        {/each}
      </tbody>
    </table>
  </div>
  <p class="small muted games">Games behind each week are in brackets.</p>
  {@render summary()}
{/snippet}

{#if view.empty}
  <ChartFrame title={view.title} subtitle={view.subtitle} notes={view.notes}>
    <p class="muted">{view.empty}</p>
  </ChartFrame>
{:else}
  <ChartFrame title={view.title} subtitle={view.subtitle} notes={view.notes} table={weekly}>
    <LineChart
      series={view.series}
      xKind="date"
      format={(value) => formatValue(STATS[stat], value)}
      label={view.caption}
    />
    {@render summary()}
  </ChartFrame>
{/if}

<style>
  .summary { margin-top: 1.25rem; overflow-x: auto; }
  .scroll { overflow-x: auto; }
  table { border-collapse: collapse; width: 100%; }
  th, td { padding: 0.45rem 0 0.45rem 1.25rem; text-align: right; white-space: nowrap; border-top: 1px solid var(--rule); }
  thead th { font-size: var(--step--1); font-weight: 500; color: var(--ink-2); border-top: 0; padding-top: 0; }
  .week { text-align: left; padding-left: 0; font-weight: 500; }
  td { color: var(--ink-2); }
  .games { margin-top: 0.6rem; }
</style>
