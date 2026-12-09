<script lang="ts">
  // What the chart does not say on its own, then each of its rows as a
  // sentence for anyone who would rather read than scan.
  let { body, words }: { body: string[]; words: string[] } = $props();
</script>

{#if body.length}
  <ul class="body">
    {#each body as line, i (i)}<li>{line}</li>{/each}
  </ul>
{/if}
{#if words.length}
  <details>
    <summary class="small">The same numbers in words</summary>
    <ul class="small">
      {#each words as line, i (i)}<li>{line}</li>{/each}
    </ul>
  </details>
{/if}

<style>
  ul { list-style: none; margin: 0; padding: 0; max-width: 52rem; }
  li + li { margin-top: 0.3rem; }
  .body { margin-top: 1.1rem; }
  details { margin-top: 1rem; }
  summary { color: var(--ink-2); cursor: pointer; width: fit-content; }
  summary:hover { color: var(--ink); }
  details ul { margin-top: 0.5rem; color: var(--ink-2); }
</style>
