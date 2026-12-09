<script lang="ts">
  // A run of recent results, oldest on the left.
  let { results }: { results: boolean[] } = $props();
  const wins = $derived(results.filter(Boolean).length);
</script>

{#if results.length}
  <span class="form" role="img" aria-label="Last {results.length}: {wins} won, {results.length - wins} lost">
    {#each results as won, i (i)}<span class:won></span>{/each}
  </span>
{:else}
  <span class="muted">-</span>
{/if}

<style>
  .form { display: inline-flex; gap: 2px; align-items: center; vertical-align: middle; }
  span > span { width: 0.45rem; height: 0.95rem; border-radius: 2px; background: var(--context); opacity: 0.55; }
  span > span.won { background: var(--measure); opacity: 1; }
</style>
