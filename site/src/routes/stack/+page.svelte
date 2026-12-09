<script lang="ts">
  import { resolve } from '$app/paths';
  import { page } from '$app/state';
  import { memberColor, memberSlots } from '#lib/charts/palette.js';
  import { loadFormations, type Formations } from '#lib/data.js';
  import { plural } from '#lib/format.js';
  import { loadRoster, modeName, modesIn, nowOf, RANGE_KEYS, RANGE_OPTIONS, rangeLabel } from '#lib/squad.js';
  import BarFigure from '#lib/stack/BarFigure.svelte';
  import TrendFigure from '#lib/stack/TrendFigure.svelte';
  import { STATS, lurkFormations, setupFormations } from '#lib/stats/index.js';
  import Select from '#lib/ui/Select.svelte';
  import Tabs from '#lib/ui/Tabs.svelte';
  import Toggles from '#lib/ui/Toggles.svelte';
  import { href, param, setParams } from '#lib/url.js';
  import {
    DEFAULT_MODE,
    DEFAULT_RANGE,
    DEFAULT_STAT,
    DEFAULT_VIEW,
    MIN_MEMBERS,
    PRESENCES,
    SIDES,
    TEAM_SIZE,
    VIEWS,
    VIEW_KEYS,
    buildScope,
    compareView,
    duosView,
    formationMaps,
    impactView,
    isFormationView,
    lurkView,
    mapsView,
    parseMembers,
    setupsView,
    spanText,
    statsFor,
    togetherView,
    trendView,
    unanalysedGames,
    usesStat,
    type BarView,
    type Presence,
    type Side,
    type StackScope,
    type ViewKey
  } from '#lib/views/stack.js';

  let { data } = $props();
  const meta = $derived(data.meta!);
  const roster = $derived(loadRoster(meta));
  const rosterIds = $derived(meta.members.map((m) => m.id));
  const selected = $derived(parseMembers(page.url.searchParams.get('m'), rosterIds));
  const view = $derived(param('view', VIEW_KEYS, DEFAULT_VIEW));
  const range = $derived(param('range', RANGE_KEYS, DEFAULT_RANGE));
  const stat = $derived(param('stat', statsFor(view), DEFAULT_STAT));
  const side = $derived(param('side', SIDES, 'all'));
  // Six or more selected can never all be on one team, so 'all' would always be empty.
  const canAllPlay = $derived(selected.length <= TEAM_SIZE);
  const presence = $derived(canAllPlay ? param('presence', PRESENCES, 'shared') : 'shared');
  const picked = $derived(selected.length >= MIN_MEMBERS);
  const slots = $derived(memberSlots(rosterIds, selected));

  // Every tab keeps the rest of the view state, so a link to any view is complete.
  const tabs = $derived(
    VIEW_KEYS.map((key) => ({
      key,
      label: VIEWS[key][0],
      href: href(resolve('/stack'), { ...Object.fromEntries(page.url.searchParams), view: key })
    }))
  );

  // On a phone the eight tabs scroll sideways, so the open one is brought into
  // view; only the strip moves, never the page.
  let tabStrip = $state<HTMLElement>();
  $effect(() => {
    const nav = tabStrip?.querySelector('nav');
    const tab = nav?.querySelector(`a[href*="view=${view}"]`) ?? nav?.querySelector('[aria-current="page"]');
    if (!nav || !tab) return;
    const frame = nav.getBoundingClientRect();
    const box = tab.getBoundingClientRect();
    if (box.left < frame.left) nav.scrollLeft -= frame.left - box.left;
    else if (box.right > frame.right) nav.scrollLeft += box.right - frame.right;
  });

  const SIDE_OPTIONS = [
    { value: 'all', label: 'Attack and defense' },
    { value: 'attack', label: 'Attack' },
    { value: 'defense', label: 'Defense' }
  ];
  const PRESENCE_OPTIONS = [
    { value: 'shared', label: 'At least two selected' },
    { value: 'all', label: 'All selected' }
  ];
  const presenceOptions = $derived(canAllPlay ? PRESENCE_OPTIONS : PRESENCE_OPTIONS.slice(0, 1));

  function barView(scope: StackScope, key: ViewKey): BarView {
    if (key === 'duos') return duosView(scope);
    if (key === 'compare') return compareView(scope, stat);
    if (key === 'impact') return impactView(scope, stat);
    if (key === 'maps') return mapsView(scope);
    return togetherView(scope);
  }

  function formationView(
    scope: StackScope,
    formations: Formations,
    key: ViewKey,
    options: { side: Side; presence: Presence; map: string }
  ): BarView {
    const rules = formations.rules_version;
    const geometry = formations.geometry_hash;
    const aggregate = {
      geometryHash: geometry,
      allPresent: options.presence === 'all',
      mapFilter: options.map === 'all' ? null : options.map,
      rulesVersion: rules
    };
    const rows = scope.data.rows_by_member;
    if (key === 'lurk') {
      const result = lurkFormations(rows, formations.facts, scope.mode, aggregate);
      const pending = unanalysedGames(result.groups, formations.facts, rules, geometry);
      return lurkView(scope, result, { presence: options.presence, pending });
    }
    const result = setupFormations(rows, formations.facts, scope.mode, aggregate);
    const pending = unanalysedGames(result.groups, formations.facts, rules, geometry);
    return setupsView(scope, result, { side: options.side, presence: options.presence, pending });
  }
</script>

<div class="head">
  <h1>Stacks</h1>
  <p class="muted">How players do when two or more of them queue together, from the games they shared.</p>
</div>

{#await roster}
  <p class="muted" role="status">Loading the squad's games...</p>
{:then rows}
  <div class="members">
    <Toggles
      label="Stack members, 2 or more"
      options={meta.members.map((m) => ({
        value: m.id,
        label: m.name,
        swatch: slots.get(m.id) === null ? undefined : memberColor(slots.get(m.id)),
        detail: (rows.get(m.id)?.length ?? 0) ? undefined : 'no saved games'
      }))}
      {selected}
      min={picked ? MIN_MEMBERS : 0}
      onchange={(ids) => setParams({ m: ids.join(',') })}
    />
    {#if selected.length && meta.members.length > MIN_MEMBERS}
      <a class="small clear" href={href(resolve('/stack'), { ...Object.fromEntries(page.url.searchParams), m: undefined })} data-sveltekit-replacestate>Clear the selection</a>
    {/if}
  </div>

  {#if !picked}
    <section class="card intro">
      {#if meta.members.length < MIN_MEMBERS}
        <h2>A stack needs at least 2 players</h2>
        <p class="muted">
          This site has games for {plural(meta.members.length, 'player')} so far. Stack views appear once a
          second player is added to the roster and the next update has run.
        </p>
      {:else}
        <h2>{selected.length ? 'Pick one more player' : 'Pick 2 or more players'}</h2>
        <p class="muted">
          Choose who is in the stack above. You will see their win rate by stack size, which pairs win
          together, each member's stats with and without the stack, their maps, trends, and the team's
          shape at first contact.
        </p>
        <p class="muted">
          Or start from a lineup that already plays together on the <a href={resolve('/')}>squad page</a>.
        </p>
      {/if}
    </section>
  {:else}
    {@const chosen = selected.flatMap((id) => rows.get(id) ?? [])}
    {@const modes = modesIn(chosen).filter((m) => m !== 'deathmatch')}
    {@const mode = param('mode', modes, modes.includes(DEFAULT_MODE) ? DEFAULT_MODE : (modes[0] ?? DEFAULT_MODE))}
    {@const selection = buildScope(meta.members, rows, selected, {
      mode,
      modeLabel: modeName(mode),
      modes,
      range,
      span: spanText(range, rangeLabel(range)),
      now: nowOf(meta),
      timeZone: meta.timezone,
      formations: isFormationView(view)
    })}
    {@const scope = selection.scope}

    {#if !scope}
      <section class="card intro">
        <h2>This stack needs at least 2 members with saved games</h2>
        <p class="muted">
          {selection.footer.join(' ')} Pick other players above, or wait for the next update to bring in
          their games.
        </p>
      </section>
    {:else}
      {@const maps = isFormationView(view) ? formationMaps(scope) : []}
      {@const map = param('map', ['all', ...maps.map((m) => m.value)], 'all')}

      <div bind:this={tabStrip}><Tabs label="Stack views" {tabs} current={view} /></div>

      <div class="controls">
        <p class="about muted">{VIEWS[view][1]}</p>
        <div class="filters">
          <Select
            label="Mode"
            value={mode}
            options={(modes.length ? modes : [mode]).map((m) => ({ value: m, label: modeName(m) }))}
            onchange={(value) => setParams({ mode: value })}
          />
          <Select label="Range" value={range} options={RANGE_OPTIONS} onchange={(value) => setParams({ range: value })} />
          {#if usesStat(view)}
            <Select
              label="Stat"
              value={stat}
              options={statsFor(view).map((key) => ({ value: key, label: STATS[key].label }))}
              onchange={(value) => setParams({ stat: value })}
            />
          {/if}
          {#if view === 'setups'}
            <Select label="Side" value={side} options={SIDE_OPTIONS} onchange={(value) => setParams({ side: value })} />
          {/if}
          {#if isFormationView(view)}
            <Select
              label="Map"
              value={map}
              options={[{ value: 'all', label: 'All maps' }, ...maps]}
              onchange={(value) => setParams({ map: value })}
            />
            <Select
              label="Members present"
              value={presence}
              options={presenceOptions}
              onchange={(value) => setParams({ presence: value })}
            />
          {/if}
        </div>
      </div>

      {#if view === 'trend'}
        <TrendFigure view={trendView(scope, stat)} {stat} />
      {:else if isFormationView(view)}
        {#await loadFormations()}
          <p class="muted" role="status">Loading the position data...</p>
        {:then formations}
          <BarFigure view={formationView(scope, formations, view, { side, presence, map })} />
        {:catch error}
          <section class="card intro">
            <h2>The position data did not load</h2>
            <p class="muted">
              {error instanceof Error ? error.message : error}. Reload the page to try again. The other views
              do not need it.
            </p>
          </section>
        {/await}
      {:else}
        <BarFigure view={barView(scope, view)} />
      {/if}
    {/if}
  {/if}
{:catch error}
  <section class="card intro">
    <h2>The squad's games did not load</h2>
    <p class="muted">{error instanceof Error ? error.message : error}. Reload the page to try again.</p>
  </section>
{/await}

<style>
  .head { margin-bottom: 1.25rem; }
  .head p { margin-top: 0.3rem; }
  .members { display: flex; flex-wrap: wrap; gap: 0.5rem 1.25rem; align-items: end; margin-bottom: 1.25rem; }
  .clear { color: var(--ink-2); padding-bottom: 0.4rem; }
  .intro { padding: 1.5rem 1.5rem 1.6rem; max-width: 44rem; }
  .intro p { margin-top: 0.6rem; }
  .controls {
    display: flex;
    flex-wrap: wrap;
    gap: 0.75rem 2rem;
    align-items: end;
    justify-content: space-between;
    margin: 1rem 0 1.25rem;
  }
  .about { flex: 1 1 16rem; padding-bottom: 0.45rem; }
  .filters { display: flex; flex-wrap: wrap; gap: 0.75rem; }
  @media (max-width: 34rem) {
    .intro { padding: 1.1rem 1rem 1.2rem; }
  }
</style>
