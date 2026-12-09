<script lang="ts">
  let {
    label,
    tabs,
    current
  }: {
    label: string;
    tabs: { key: string; label: string; href: string }[];
    current: string;
  } = $props();
</script>

<nav class="tabs" aria-label={label}>
  {#each tabs as tab (tab.key)}
    <a href={tab.href} aria-current={tab.key === current ? 'page' : undefined} data-sveltekit-reset="false" data-sveltekit-replacestate>
      {tab.label}
    </a>
  {/each}
</nav>

<style>
  .tabs {
    display: flex;
    gap: 0.15rem;
    overflow-x: auto;
    border-bottom: 1px solid var(--rule);
    scrollbar-width: thin;
  }
  a {
    padding: 0.55rem 0.8rem;
    text-decoration: none;
    color: var(--ink-2);
    white-space: nowrap;
    border-bottom: 2px solid transparent;
    margin-bottom: -1px;
  }
  a:hover { color: var(--ink); }
  a[aria-current='page'] { color: var(--ink); font-weight: 600; border-bottom-color: var(--measure); }
</style>
