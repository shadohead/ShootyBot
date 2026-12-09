<script lang="ts">
  import type { Snippet } from 'svelte';
  import type { Finding } from '#lib/views/finding.js';
  import ChartFrame from './ChartFrame.svelte';

  // A finding with its chart: the title states it, the chart shows it, the
  // sentences under it say it again in words. With too little data the chart
  // gives way to what is missing.
  let { finding, children, table }: { finding: Finding; children: Snippet; table?: Snippet } = $props();
</script>

<ChartFrame title={finding.title} subtitle={finding.subtitle} notes={finding.notes} table={finding.empty ? undefined : table}>
  {#if finding.empty}
    <p class="empty muted">{finding.empty}</p>
  {:else}
    {@render children()}
  {/if}
  {#if finding.body.length}
    <div class="say">
      {#each finding.body as line (line)}<p>{line}</p>{/each}
    </div>
  {/if}
</ChartFrame>

<style>
  .empty { max-width: 44rem; padding: 0.5rem 0 0.25rem; }
  .say { margin-top: 1.1rem; max-width: 46rem; }
  .say p + p { margin-top: 0.3rem; }
</style>
