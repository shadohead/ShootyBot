<script lang="ts">
  import '../app.css';
  import { resolve } from '$app/paths';
  import { page } from '$app/state';
  import { ago } from '#lib/format.js';

  let { data, children } = $props();

  const links = [
    { path: '/', label: 'Squad' },
    { path: '/player', label: 'Players' },
    { path: '/stack', label: 'Stacks' },
    { path: '/about', label: 'About the numbers' }
  ] as const;

  const here = $derived(page.url.pathname);
  const isCurrent = (path: string) => {
    const target = resolve(path as '/');
    return path === '/' ? here === target : here.startsWith(target);
  };

  function toggleTheme() {
    const root = document.documentElement;
    const dark = root.dataset.theme
      ? root.dataset.theme === 'dark'
      : !window.matchMedia('(prefers-color-scheme: light)').matches;
    root.dataset.theme = dark ? 'light' : 'dark';
    try {
      localStorage.setItem('theme', root.dataset.theme);
    } catch {
      // Private browsing: the choice just lasts for this visit.
    }
  }
</script>

<svelte:head>
  <title>ShootyBot stats</title>
  <meta name="description" content="Valorant stats for the squad: trends, what goes with winning, and how the stack plays together." />
</svelte:head>

<a class="skip" href="#main">Skip to content</a>
<header>
  <div class="bar">
    <a class="brand display" href={resolve('/')}>ShootyBot stats</a>
    <nav aria-label="Sections">
      {#each links as link (link.path)}
        <a href={resolve(link.path)} aria-current={isCurrent(link.path) ? 'page' : undefined}>{link.label}</a>
      {/each}
    </nav>
    <button class="theme" type="button" onclick={toggleTheme}>Light / dark</button>
  </div>
</header>

<main id="main">
  {#if data.meta}
    {#if data.meta.sync.failed.length || data.meta.sync.unresolved.length}
      <p class="notice small" role="status">
        The last update could not refresh
        {[...data.meta.sync.failed, ...data.meta.sync.unresolved].join(', ')}, so those games may be behind.
      </p>
    {/if}
    {@render children()}
  {:else}
    <section class="empty card">
      <h1>No stats published yet</h1>
      <p class="muted">
        The site reads data that a scheduled job exports. It has not produced any yet
        ({data.metaError}). Check the latest run of the "Stats site" workflow.
      </p>
    </section>
  {/if}
</main>

<footer class="small muted">
  {#if data.meta}
    <p>
      Updated {ago(data.meta.generated_at)}. Match data from the Henrik API, days and weeks in
      {data.meta.timezone} time.
    </p>
  {/if}
  <p>These are patterns in the squad's own games, not proof of cause. <a href={resolve('/about')}>How the numbers are made</a>.</p>
</footer>

<style>
  .skip { position: absolute; left: -999px; top: 0; background: var(--surface); padding: 0.5rem 0.8rem; z-index: 10; }
  .skip:focus { left: 0.5rem; top: 0.5rem; }
  header { border-bottom: 1px solid var(--rule); background: var(--surface); position: sticky; top: 0; z-index: 5; }
  .bar {
    max-width: var(--measure-width);
    margin: 0 auto;
    padding: 0 1.25rem;
    display: flex;
    align-items: center;
    gap: 1.5rem;
    min-height: 3.25rem;
  }
  .brand { font-size: var(--step-1); text-decoration: none; white-space: nowrap; font-weight: 800; }
  nav { display: flex; gap: 0.25rem; flex: 1; overflow-x: auto; scrollbar-width: none; }
  nav a {
    padding: 0.95rem 0.7rem 0.85rem;
    text-decoration: none;
    color: var(--ink-2);
    white-space: nowrap;
    border-bottom: 2px solid transparent;
  }
  nav a:hover { color: var(--ink); }
  nav a[aria-current='page'] { color: var(--ink); font-weight: 600; border-bottom-color: var(--ink); }
  .theme {
    font: inherit;
    font-size: var(--step--1);
    color: var(--ink-2);
    background: none;
    border: 1px solid var(--rule-strong);
    border-radius: var(--radius);
    padding: 0.25rem 0.6rem;
    cursor: pointer;
    white-space: nowrap;
  }
  .theme:hover { color: var(--ink); }
  main { max-width: var(--measure-width); margin: 0 auto; padding: 1.75rem 1.25rem 3rem; }
  .notice { border-left: 3px solid var(--s4); padding: 0.4rem 0.8rem; margin-bottom: 1.25rem; background: var(--surface); }
  .empty { padding: 2rem; max-width: 40rem; }
  .empty p { margin-top: 0.6rem; }
  footer {
    max-width: var(--measure-width);
    margin: 0 auto;
    padding: 1.25rem 1.25rem 2.5rem;
    border-top: 1px solid var(--rule);
  }
  footer p + p { margin-top: 0.3rem; }
  @media (max-width: 40rem) {
    .bar { flex-wrap: wrap; gap: 0 1rem; padding: 0.5rem 0.9rem 0; }
    .brand { flex: 1; }
    nav { order: 3; flex-basis: 100%; margin: 0 -0.7rem; }
    nav a { padding: 0.6rem 0.7rem 0.55rem; }
    main { padding: 1.25rem 0.9rem 2.5rem; }
  }
</style>
