<script lang="ts">
  import type { Snippet } from 'svelte';

  let {
    title,
    subtitle = '',
    notes = [],
    children,
    table
  }: {
    /** The finding, stated in words and numbers. */
    title: string;
    /** Who, which mode, which range, how many games. */
    subtitle?: string;
    /** Caveats and method notes, shown under the chart. */
    notes?: string[];
    children: Snippet;
    /** The same numbers as a table; adds a Chart / Table switch. */
    table?: Snippet;
  } = $props();

  let showTable = $state(false);
</script>

<figure class="frame card">
  <figcaption>
    <div class="titles">
      <h3>{title}</h3>
      {#if subtitle}<p class="muted small">{subtitle}</p>{/if}
    </div>
    {#if table}
      <div class="switch" role="group" aria-label="View as">
        <button type="button" aria-pressed={!showTable} onclick={() => (showTable = false)}>Chart</button>
        <button type="button" aria-pressed={showTable} onclick={() => (showTable = true)}>Table</button>
      </div>
    {/if}
  </figcaption>
  <div class="body">
    {#if table && showTable}{@render table()}{:else}{@render children()}{/if}
  </div>
  {#if notes.length}
    <ul class="notes small muted">
      {#each notes as note (note)}<li>{note}</li>{/each}
    </ul>
  {/if}
</figure>

<style>
  .frame { margin: 0; padding: 1.1rem 1.25rem 1.2rem; }
  figcaption { display: flex; gap: 1rem; align-items: flex-start; justify-content: space-between; }
  .titles { max-width: 46rem; }
  .titles p { margin-top: 0.2rem; }
  .body { margin-top: 1rem; }
  .switch { display: flex; flex: none; border: 1px solid var(--rule-strong); border-radius: var(--radius); overflow: hidden; }
  .switch button {
    font: inherit;
    font-size: var(--step--1);
    color: var(--ink-2);
    background: none;
    border: 0;
    padding: 0.25rem 0.65rem;
    cursor: pointer;
  }
  .switch button[aria-pressed='true'] { background: var(--surface-2); color: var(--ink); font-weight: 600; }
  .notes { margin: 1rem 0 0; padding: 0.8rem 0 0; border-top: 1px solid var(--rule); list-style: none; max-width: 52rem; }
  .notes li + li { margin-top: 0.3rem; }
  @media (max-width: 34rem) {
    .frame { padding: 0.9rem 0.9rem 1rem; }
    figcaption { flex-direction: column; }
  }
</style>
