<script lang="ts">
  // One stack view drawn as the shared bar list: the finding as the title,
  // the bars, then the same numbers in words.
  import BarList from '#lib/charts/BarList.svelte';
  import ChartFrame from '#lib/charts/ChartFrame.svelte';
  import type { BarView } from '#lib/views/stack.js';
  import Words from './Words.svelte';

  let { view }: { view: BarView } = $props();
</script>

<ChartFrame title={view.title} subtitle={view.subtitle} notes={view.notes}>
  {#if view.empty}
    <p class="muted">{view.empty}</p>
  {:else}
    <!-- Wide tables scroll inside the card at in-between widths, never the page. -->
    <div class="bars">
      <BarList
        rows={view.rows}
        columns={view.columns}
        labelHeader={view.labelHeader}
        valueHeader={view.valueHeader}
        max={view.max}
        reference={view.reference}
        legend={view.legend}
        caption={view.caption}
      />
    </div>
  {/if}
  <Words body={view.body} words={view.words} />
</ChartFrame>

<style>
  .bars { overflow-x: auto; }
</style>
