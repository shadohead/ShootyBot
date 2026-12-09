<script lang="ts">
  import { resolve } from '$app/paths';
  import BarList, { type BarRow } from '#lib/charts/BarList.svelte';
  import ChartFrame from '#lib/charts/ChartFrame.svelte';
  import FindingFrame from '#lib/charts/FindingFrame.svelte';
  import LineChart from '#lib/charts/LineChart.svelte';
  import Scatter from '#lib/charts/Scatter.svelte';
  import { modeColor } from '#lib/charts/palette.js';
  import { loadPlayer, type MatchRow } from '#lib/data.js';
  import { dateText, plural } from '#lib/format.js';
  import CareerTable from '#lib/player/CareerTable.svelte';
  import MatchLog from '#lib/player/MatchLog.svelte';
  import { describe, modeName, modesIn, nowOf, RANGE_KEYS, RANGE_OPTIONS } from '#lib/squad.js';
  import {
    DEFAULT_MODES,
    DIMENSIONS,
    GRANULARITIES,
    STATS,
    STAT_KEYS,
    WARMUP_MODES,
    formatValue,
    type Dimension,
    type StatKey
  } from '#lib/stats/index.js';
  import Select from '#lib/ui/Select.svelte';
  import Tabs from '#lib/ui/Tabs.svelte';
  import Toggles from '#lib/ui/Toggles.svelte';
  import { href, param, setParams } from '#lib/url.js';
  import {
    buildScope,
    career,
    factorsView,
    levelsView,
    linkView,
    splitView,
    trendView,
    warmupView,
    weaponKills
  } from '#lib/views/player.js';
  import { memberRank } from '#lib/views/squad.js';
  import { page } from '$app/state';

  const VIEWS = [
    ['overview', 'All stats'],
    ['trends', 'Trends'],
    ['factors', 'Wins against losses'],
    ['levels', 'Win rate by level'],
    ['link', 'Stat against stat'],
    ['warmup', 'Warm-up'],
    ['split', 'Breakdown'],
    ['matches', 'Games']
  ] as const;
  type View = (typeof VIEWS)[number][0];
  const VIEW_KEYS = VIEWS.map(([key]) => key);
  const DIMENSION_KEYS = Object.keys(DIMENSIONS) as Dimension[];
  const GRANULARITY_KEYS = Object.keys(GRANULARITIES);

  let { data } = $props();
  const meta = $derived(data.meta!);
  const member = $derived(
    meta.members.find((m) => m.id === page.url.searchParams.get('p')) ?? meta.members[0]
  );
  const view = $derived(param<View>('view', VIEW_KEYS, 'overview'));
  // A career reads best over everything; relationships need a season's worth of games.
  const range = $derived(param('range', RANGE_KEYS, view === 'overview' ? 'all' : '90d'));
  const rows = $derived(member ? loadPlayer(member.id) : Promise.resolve([] as MatchRow[]));

  const statOptions = (keys: readonly StatKey[] = STAT_KEYS) =>
    keys.map((key) => ({ value: key, label: STATS[key].label }));
  const modeOptions = (modes: readonly string[]) => modes.map((m) => ({ value: m, label: modeName(m) }));
  const link = (changes: Record<string, string | undefined>) => {
    const query: Record<string, string | undefined> = {};
    for (const [key, value] of page.url.searchParams) query[key] = value;
    return href(resolve('/player'), { ...query, ...changes });
  };
  const xText = (x: number, kind: 'index' | 'date') =>
    kind === 'date' ? dateText(new Date(x).toISOString(), 'UTC', true) : `Game ${x}`;
</script>

{#if !member}
  <section class="card pad"><h1>No players on the roster yet</h1></section>
{:else}
  {@const rank = memberRank(member)}
  <div class="head">
    <div>
      <h1>{member.name}</h1>
      <p class="muted">
        {#if rank?.tier}{rank.tier}{#if rank.rr !== null}, {rank.rr} RR{/if}{#if rank.peak}, peak {rank.peak}{/if}.{/if}
        {plural(member.games, 'game')} on record{member.first_game ? ` since ${dateText(member.first_game, meta.timezone, true)}` : ''}{member.accounts.length > 1 ? `, ${member.accounts.length} accounts combined` : ''}.
      </p>
    </div>
    <div class="filters">
      <Select
        label="Player"
        value={member.id}
        options={meta.members.map((m) => ({ value: m.id, label: m.name }))}
        onchange={(value) => setParams({ p: value })}
      />
      <Select label="Range" value={range} options={RANGE_OPTIONS} onchange={(value) => setParams({ range: value })} />
    </div>
  </div>

  <Tabs
    label="Views"
    current={view}
    tabs={VIEWS.map(([key, label]) => ({ key, label, href: link({ view: key, p: member.id }) }))}
  />

  {#await rows}
    <p class="muted wait" role="status">Loading {member.name}'s games...</p>
  {:then all}
    {@const modes = modesIn(all)}
    {@const scope = buildScope(member.name, all, modes, range, nowOf(meta), meta.timezone)}
    {@const inRange = modesIn(scope.rows)}
    {@const matchModes = modes.filter((m) => !WARMUP_MODES.has(m))}
    {@const fallback = modes.includes('competitive') ? 'competitive' : (modes[0] ?? 'competitive')}
    {@const mode = param('mode', view === 'warmup' ? matchModes : modes, view === 'warmup' && WARMUP_MODES.has(fallback) ? (matchModes[0] ?? fallback) : fallback)}
    {@const stat = param<StatKey>('stat', view === 'levels' ? STAT_KEYS.filter((k) => k !== 'win') : STAT_KEYS, 'hs')}

    <div class="panel">
      {#if !all.length}
        <section class="card pad">
          <h2>No games recorded for {member.name} yet</h2>
          <p class="muted">Games appear after the next update that finds this account's match history.</p>
        </section>
      {:else if view === 'overview'}
        {@const table = career(scope.rows, inRange)}
        {@const weapons = weaponKills(scope.rows)}
        {@const weaponRows = weapons.slice(0, 12).map((w): BarRow => ({ key: w.weapon, label: w.weapon, value: w.kills, display: String(w.kills) }))}
        {#if !inRange.length}
          <section class="card pad"><p class="muted">No games in {scope.span}. Try a longer range.</p></section>
        {:else}
          <section class="card table" aria-labelledby="career-title">
            <div class="pad">
              <h2 id="career-title">Every stat, by mode</h2>
              <p class="muted small">{member.name}, {scope.span}. A dash means the stat was not measured there, never a zero.</p>
            </div>
            <CareerTable career={table} caption="Every stat for {member.name}, one column per game mode" />
          </section>
          {#if weaponRows.length}
            <ChartFrame
              title="{weapons[0].weapon} is {member.name}'s most used weapon: {plural(weapons[0].kills, 'kill')}"
              subtitle="{member.name}, kills by weapon in analysed games, {scope.span}"
            >
              <BarList rows={weaponRows} labelHeader="Weapon" valueHeader="Kills" caption="Kills by weapon" />
            </ChartFrame>
          {/if}
        {/if}
      {:else if view === 'trends'}
        {@const chosenParam = page.url.searchParams.get('modes')?.split(',').filter((m) => modes.includes(m)) ?? []}
        {@const defaults = DEFAULT_MODES.filter((m) => modes.includes(m))}
        {@const chosen = chosenParam.length ? chosenParam : defaults.length ? defaults : modes.slice(0, 1)}
        {@const gran = param('gran', GRANULARITY_KEYS, 'game')}
        {@const finding = trendView(scope, stat, chosen, gran, modeColor)}
        <div class="controls">
          <Select label="Stat" value={stat} options={statOptions()} onchange={(value) => setParams({ stat: value })} />
          <Select
            label="Points"
            value={gran}
            options={GRANULARITY_KEYS.map((g) => ({ value: g, label: GRANULARITIES[g] }))}
            onchange={(value) => setParams({ gran: value })}
          />
          <Toggles
            label="Modes"
            options={modes.map((m) => ({ value: m, label: modeName(m), swatch: modeColor(m) }))}
            selected={chosen}
            min={1}
            onchange={(value) => setParams({ modes: value.join(',') })}
          />
        </div>
        <p class="muted small about">{describe(STATS[stat])}.</p>
        <FindingFrame {finding}>
          <LineChart
            series={finding.series}
            xKind={finding.xKind}
            format={(v) => formatValue(STATS[stat], v)}
            label="{STATS[stat].label} over time for {member.name}"
          />
          {#snippet table()}
            <div class="scroll">
              <table class="plain num">
                <thead>
                  <tr>
                    <th scope="col" class="left">{finding.xKind === 'date' ? 'Starting' : 'Game'}</th>
                    <th scope="col" class="left">Mode</th>
                    <th scope="col">{STATS[stat].label}</th>
                    <th scope="col">Games</th>
                  </tr>
                </thead>
                <tbody>
                  {#each finding.series as s (s.key)}
                    {#each s.points as p (p.x)}
                      <tr>
                        <td class="left">{xText(p.x, finding.xKind)}</td>
                        <td class="left">{s.label}</td>
                        <td>{formatValue(STATS[stat], p.y)}</td>
                        <td>{p.n ?? 1}</td>
                      </tr>
                    {/each}
                  {/each}
                </tbody>
              </table>
            </div>
          {/snippet}
        </FindingFrame>
        {#if finding.rows.length}
          <section class="card table" aria-label="Summary by mode">
            <div class="scroll">
              <table class="plain num">
                <thead>
                  <tr>
                    <th scope="col" class="left">Mode</th>
                    <th scope="col">{STATS[stat].label}</th>
                    <th scope="col">Games</th>
                    <th scope="col">Latest {finding.window || ''} games</th>
                    <th scope="col">The {finding.window || ''} before</th>
                    <th scope="col">Change</th>
                  </tr>
                </thead>
                <tbody>
                  {#each finding.rows as row (row.mode)}
                    <tr>
                      <th scope="row" class="left"><span class="dot" style:background={modeColor(row.mode)}></span>{row.label}</th>
                      <td class="strong">{row.overall}</td>
                      <td>{row.games}</td>
                      <td>{row.recent}</td>
                      <td>{row.previous}</td>
                      <td class={row.change.tone}>{row.change.text}</td>
                    </tr>
                  {/each}
                </tbody>
              </table>
            </div>
          </section>
        {/if}
      {:else if view === 'factors'}
        {@const finding = factorsView(scope, mode)}
        <div class="controls">
          <Select label="Mode" value={mode} options={modeOptions(modes)} onchange={(value) => setParams({ mode: value })} />
        </div>
        <FindingFrame {finding}>
          <BarList
            rows={finding.rows}
            columns={['In wins', 'In losses', 'Wins / losses']}
            labelHeader="Stat"
            valueHeader="Gap between wins and losses"
            legend={finding.legend}
            caption="Stats ranked by how much they differ between wins and losses"
          />
        </FindingFrame>
      {:else if view === 'levels'}
        {@const finding = levelsView(scope, mode, stat)}
        <div class="controls">
          <Select label="Mode" value={mode} options={modeOptions(modes)} onchange={(value) => setParams({ mode: value })} />
          <Select
            label="Stat"
            value={stat}
            options={statOptions(STAT_KEYS.filter((k) => k !== 'win'))}
            onchange={(value) => setParams({ stat: value })}
          />
        </div>
        <FindingFrame {finding}>
          <BarList
            rows={finding.rows}
            columns={['Games', 'Record']}
            labelHeader="{STATS[stat].label} level"
            valueHeader="Win rate"
            max={100}
            reference={finding.overall === null ? undefined : { value: finding.overall, label: `Overall ${Math.round(finding.overall)}%` }}
            legend={finding.legend}
            caption="Win rate in low, middle and high {STATS[stat].label} games"
          />
        </FindingFrame>
      {:else if view === 'link'}
        {@const xMode = param('xmode', modes, modes.includes('teamdeathmatch') ? 'teamdeathmatch' : mode)}
        {@const xStat = param<StatKey>('xstat', STAT_KEYS, 'hs')}
        {@const finding = linkView(scope, xMode, xStat, mode, stat)}
        <div class="controls">
          <Select label="Across: mode" value={xMode} options={modeOptions(modes)} onchange={(value) => setParams({ xmode: value })} />
          <Select label="Across: stat" value={xStat} options={statOptions()} onchange={(value) => setParams({ xstat: value })} />
          <Select label="Up: mode" value={mode} options={modeOptions(modes)} onchange={(value) => setParams({ mode: value })} />
          <Select label="Up: stat" value={stat} options={statOptions()} onchange={(value) => setParams({ stat: value })} />
        </div>
        <FindingFrame {finding}>
          {#if finding.rel}
            <Scatter
              points={finding.rel.points}
              slope={finding.rel.slope}
              intercept={finding.rel.intercept}
              clearTrend={finding.clearTrend}
              xTitle={finding.xLabel}
              yTitle={finding.yLabel}
              formatX={(v) => formatValue(STATS[xStat], v)}
              formatY={(v) => formatValue(STATS[stat], v)}
              unit={finding.rel.unit}
              label="{finding.xLabel} against {finding.yLabel} for {member.name}"
            />
          {/if}
          {#snippet table()}
            <div class="scroll">
              <table class="plain num">
                <thead>
                  <tr><th scope="col">{finding.xLabel}</th><th scope="col">{finding.yLabel}</th></tr>
                </thead>
                <tbody>
                  {#each finding.rel?.points ?? [] as point, i (i)}
                    <tr><td>{formatValue(STATS[xStat], point[0])}</td><td>{formatValue(STATS[stat], point[1])}</td></tr>
                  {/each}
                </tbody>
              </table>
            </div>
          {/snippet}
        </FindingFrame>
      {:else if view === 'warmup'}
        {@const finding = warmupView(scope, mode)}
        <div class="controls">
          <Select label="Mode" value={mode} options={modeOptions(matchModes)} onchange={(value) => setParams({ mode: value })} />
        </div>
        <FindingFrame {finding}>
          <div class="groups">
            {#each finding.groups as group (group.stat)}
              <BarList
                rows={group.rows}
                columns={['Eligible games', 'Difference']}
                labelHeader={group.label}
                caption="{group.label} with and without a recorded warm-up"
              />
            {/each}
          </div>
        </FindingFrame>
      {:else if view === 'split'}
        {@const dimension = param<Dimension>('dim', DIMENSION_KEYS, 'map')}
        {@const finding = splitView(scope, mode, stat, dimension)}
        <div class="controls">
          <Select label="Mode" value={mode} options={modeOptions(modes)} onchange={(value) => setParams({ mode: value })} />
          <Select label="Stat" value={stat} options={statOptions()} onchange={(value) => setParams({ stat: value })} />
          <Select
            label="Split by"
            value={dimension}
            options={DIMENSION_KEYS.map((d) => ({ value: d, label: DIMENSIONS[d] }))}
            onchange={(value) => setParams({ dim: value })}
          />
        </div>
        <FindingFrame {finding}>
          <BarList
            rows={finding.rows}
            columns={['Games']}
            labelHeader={DIMENSIONS[dimension]}
            valueHeader={STATS[stat].label}
            reference={finding.overall ? { value: finding.overall.value, label: finding.overall.text } : undefined}
            legend={finding.legend}
            caption="{STATS[stat].label} by {DIMENSIONS[dimension].toLowerCase()}"
          />
        </FindingFrame>
      {:else}
        {@const only = param('mode', ['all', ...modes], 'all')}
        {@const log = scope.rows.filter((r) => only === 'all' || r.mode === only).reverse()}
        <div class="controls">
          <Select
            label="Mode"
            value={only}
            options={[{ value: 'all', label: 'Every mode' }, ...modeOptions(modes)]}
            onchange={(value) => setParams({ mode: value === 'all' ? null : value, page: null })}
          />
        </div>
        <section class="card table" aria-labelledby="log-title">
          <div class="pad">
            <h2 id="log-title">{plural(log.length, 'game')} in {scope.span}</h2>
            <p class="muted small">Newest first. KAST and first bloods need the full round analysis, so some games show a dash.</p>
          </div>
          {#if log.length}
            <MatchLog
              rows={log}
              timeZone={meta.timezone}
              page={Number(page.url.searchParams.get('page')) || 1}
              onpage={(next) => setParams({ page: next > 1 ? String(next) : null })}
            />
          {:else}
            <p class="muted pad">No games here. Try a longer range or another mode.</p>
          {/if}
        </section>
      {/if}
    </div>
  {:catch error}
    <section class="card pad">
      <h2>{member.name}'s games did not load</h2>
      <p class="muted">{error instanceof Error ? error.message : error}. Reload the page to try again.</p>
    </section>
  {/await}
{/if}

<style>
  .head { display: flex; flex-wrap: wrap; gap: 1rem 2rem; align-items: end; justify-content: space-between; margin-bottom: 1.1rem; }
  .head p { margin-top: 0.3rem; max-width: 44rem; }
  .filters, .controls { display: flex; gap: 0.75rem 1rem; flex-wrap: wrap; align-items: end; }
  .controls { margin-bottom: 1rem; }
  .about { margin: -0.4rem 0 1rem; }
  .panel { margin-top: 1.25rem; display: grid; gap: 1.25rem; grid-template-columns: minmax(0, 1fr); }
  .panel > :global(*) { min-width: 0; }
  .panel > .controls, .panel > .about { margin-bottom: 0; margin-top: 0; }
  .wait { margin-top: 1.25rem; }
  .pad { padding: 1.1rem 1.25rem; }
  .pad p { margin-top: 0.3rem; }
  .table { overflow: hidden; padding-bottom: 0.6rem; }
  .groups { display: grid; gap: 1.4rem; }
  .scroll { overflow-x: auto; }
  .plain { border-collapse: collapse; width: 100%; }
  .plain th, .plain td { padding: 0.5rem 0.9rem; text-align: right; white-space: nowrap; border-bottom: 1px solid var(--rule); }
  .plain thead th { font-size: var(--step--1); font-weight: 500; color: var(--ink-2); background: var(--surface-2); }
  .plain tbody th { font-weight: 500; }
  .plain .left { text-align: left; }
  .plain tbody tr:last-child > * { border-bottom: 0; }
  .strong { font-weight: 650; }
  .good { color: var(--good-ink); }
  .bad { color: var(--bad-ink); }
  .muted { color: var(--ink-2); }
  .dot { display: inline-block; width: 0.6rem; height: 0.6rem; border-radius: 50%; margin-right: 0.5rem; }
  @media (max-width: 40rem) {
    .pad { padding: 0.9rem; }
    .plain th, .plain td { padding: 0.45rem 0.6rem; }
  }
</style>
