<script lang="ts">
  import { resolve } from '$app/paths';
  import BarList, { type BarRow } from '#lib/charts/BarList.svelte';
  import ChartFrame from '#lib/charts/ChartFrame.svelte';
  import { dateText, list, percent, plural } from '#lib/format.js';
  import { loadRoster, modeName, modesIn, nowOf, RANGE_KEYS, RANGE_OPTIONS, rangeLabel } from '#lib/squad.js';
  import { STATS, formatValue, MIN_STACK_GROUP_GAMES } from '#lib/stats/index.js';
  import AddPlayer from '#lib/ui/AddPlayer.svelte';
  import Form from '#lib/ui/Form.svelte';
  import Select from '#lib/ui/Select.svelte';
  import { href, param, setParams } from '#lib/url.js';
  import { buildSquad, stat } from '#lib/views/squad.js';

  let { data } = $props();
  const meta = $derived(data.meta!);
  const roster = $derived(loadRoster(meta));
  const range = $derived(param('range', RANGE_KEYS, '30d'));
  const names = $derived(new Map(meta.members.map((m) => [m.id, m.name])));
  let showAll = $state(false);

  const SHOWN = 10;
  const when = (ms: number) => dateText(new Date(ms).toISOString(), meta.timezone);
  const result = (won: number | null) => (won === null ? 'Draw' : won ? 'Won' : 'Lost');
</script>

{#await roster}
  <p class="muted" role="status">Loading the squad's games...</p>
{:then rows}
  {@const modes = modesIn([...rows.values()].flat())}
  {@const mode = param('mode', modes, modes.includes('competitive') ? 'competitive' : (modes[0] ?? 'competitive'))}
  {@const view = buildSquad(meta, rows, mode, range, nowOf(meta))}
  {@const span = range === 'all' ? 'on record' : `in the last ${rangeLabel(range)}`}
  {@const played = view.lines.filter((l) => l.totals.games > 0)}

  <div class="head">
    <div>
      <h1>The squad</h1>
      <p class="muted">
        {plural(meta.members.length, 'player')},
        {plural(played.reduce((n, l) => n + l.totals.games, 0), `${modeName(mode)} game`)} {span}.
      </p>
    </div>
    <div class="filters">
      <Select
        label="Mode"
        value={mode}
        options={modes.map((m) => ({ value: m, label: modeName(m) }))}
        onchange={(value) => setParams({ mode: value })}
      />
      <Select label="Range" value={range} options={RANGE_OPTIONS} onchange={(value) => setParams({ range: value })} />
    </div>
  </div>

  <section class="card board" aria-label="Scoreboard">
    <div class="scroll">
      <table class="num">
        <thead>
          <tr>
            <th scope="col" class="who">Player</th>
            <th scope="col">Games</th>
            <th scope="col">Record</th>
            <th scope="col">Win rate</th>
            <th scope="col">K/D</th>
            <th scope="col">ACS</th>
            <th scope="col">ADR</th>
            <th scope="col">Headshots</th>
            <th scope="col" class="form">Last 10</th>
          </tr>
        </thead>
        <tbody>
          {#each view.lines as line (line.member.id)}
            {@const t = line.totals}
            <tr class:idle={t.games === 0}>
              <th scope="row" class="who">
                <a href={href(resolve('/player'), { p: line.member.id, mode, range })}>{line.member.name}</a>
                <span class="small muted rank">
                  {#if line.rank?.tier}{line.rank.tier}{#if line.rank.rr !== null}, {line.rank.rr} RR{/if}{:else}Unranked{/if}
                </span>
              </th>
              {#if t.games}
                <td>{t.games}</td>
                <td>{t.decided ? `${t.wins}-${t.decided - t.wins}` : '-'}</td>
                <td>{formatValue(STATS.win, stat('win', t))}</td>
                <td>{formatValue(STATS.kd, stat('kd', t))}</td>
                <td>{formatValue(STATS.acs, stat('acs', t))}</td>
                <td>{formatValue(STATS.adr, stat('adr', t))}</td>
                <td>{formatValue(STATS.hs, stat('hs', t))}</td>
                <td class="form"><Form results={line.form} /></td>
              {:else}
                <td colspan="8" class="none muted">No {modeName(mode)} games {span}</td>
              {/if}
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  </section>

  {@const ranked = view.lineups.filter((l) => l.decided >= MIN_STACK_GROUP_GAMES)}
  {@const top = ranked[0]}
  {@const lineupRows = view.lineups.slice(0, 8).map((l): BarRow => ({
    key: l.key,
    label: list(l.member_ids.map((id) => names.get(id) ?? id)),
    value: l.decided ? (l.wins / l.decided) * 100 : null,
    display: l.decided ? percent(l.wins / l.decided) : '-',
    tone: l.decided >= MIN_STACK_GROUP_GAMES ? 'measure' : 'context',
    cols: [String(l.games), l.decided ? `${l.wins}-${l.decided - l.wins}` : '-', when(l.last)],
    href: href(resolve('/stack'), { m: l.key, mode, range })
  }))}

  <div class="pair">
    <ChartFrame
      title={view.lineups.length === 0
        ? `No ${modeName(mode)} games together ${span}`
        : top
          ? `${list(top.member_ids.map((id) => names.get(id) ?? id))} queue together most: ${plural(top.games, 'game')}, ${percent(top.wins / top.decided)} won`
          : `${plural(view.lineups.length, 'lineup')} played together, none ${MIN_STACK_GROUP_GAMES} times yet`}
      subtitle="Lineups by games together, with the win rate of each. Pick one to see how it plays."
      notes={view.lineups.some((l) => l.decided < MIN_STACK_GROUP_GAMES)
        ? [`Gray bars have fewer than ${MIN_STACK_GROUP_GAMES} decided games, too few to read a win rate from.`]
        : []}
    >
      {#if lineupRows.length}
        <BarList
          rows={lineupRows}
          columns={['Games', 'Record', 'Last played']}
          labelHeader="Lineup"
          valueHeader="Win rate"
          max={100}
          caption="Win rate of each lineup that played together"
        />
      {:else}
        <p class="muted">Try a longer range, or another mode.</p>
      {/if}
    </ChartFrame>

    <section class="card games" aria-labelledby="games-title">
      <h3 id="games-title">Games together</h3>
      {#if view.shared.length}
        <ol>
          {#each showAll ? view.shared : view.shared.slice(0, SHOWN) as game (game.match_id + game.member_ids.join())}
            <li>
              <span class="result" class:won={game.won === 1} class:lost={game.won === 0}>{result(game.won)}</span>
              <span class="what">
                <span>{game.map ?? 'Unknown map'}</span>
                <span class="small muted">{when(game.dt)}</span>
              </span>
              <span class="lines small num">
                {#each game.member_ids as id (id)}
                  {@const row = game.rows.get(id)}
                  <span><span class="muted">{names.get(id) ?? id}</span> {row?.kills ?? 0}/{row?.deaths ?? 0}/{row?.assists ?? 0}</span>
                {/each}
              </span>
            </li>
          {/each}
        </ol>
        {#if view.shared.length > SHOWN}
          <button type="button" class="more small" onclick={() => (showAll = !showAll)}>
            {showAll ? `Show the latest ${SHOWN}` : `Show all ${view.shared.length}`}
          </button>
        {/if}
      {:else}
        <p class="muted">No two players shared a {modeName(mode)} game {span}.</p>
      {/if}
    </section>
  </div>

  {#if meta.repository}
    <AddPlayer repository={meta.repository} members={meta.members} />
  {/if}
{:catch error}
  <section class="card problem">
    <h1>The squad's games did not load</h1>
    <p class="muted">{error instanceof Error ? error.message : error}. Reload the page to try again.</p>
  </section>
{/await}

<style>
  .head { display: flex; flex-wrap: wrap; gap: 1rem 2rem; align-items: end; justify-content: space-between; margin-bottom: 1.25rem; }
  .head p { margin-top: 0.3rem; }
  .filters { display: flex; gap: 0.75rem; flex-wrap: wrap; }

  .board { overflow: hidden; }
  .scroll { overflow-x: auto; }
  table { border-collapse: collapse; width: 100%; }
  th, td { padding: 0.7rem 0.9rem; text-align: right; white-space: nowrap; border-bottom: 1px solid var(--rule); }
  tbody tr:last-child > * { border-bottom: 0; }
  thead th { font-size: var(--step--1); font-weight: 500; color: var(--ink-2); padding-block: 0.55rem; background: var(--surface-2); }
  .who { text-align: left; position: sticky; left: 0; background: var(--surface); }
  thead .who { background: var(--surface-2); }
  tbody .who { font-weight: 650; font-size: var(--step-1); font-variation-settings: 'wdth' 88; }
  .rank { display: block; font-weight: 400; font-variation-settings: 'wdth' 100; margin-top: 0.1rem; }
  td { font-size: var(--step-1); }
  .form { text-align: left; padding-left: 1.4rem; }
  .none { text-align: left; font-size: var(--step-0); }
  .idle .who a { color: var(--ink-2); }

  .pair { display: grid; grid-template-columns: minmax(0, 3fr) minmax(0, 2fr); gap: 1.25rem; margin-top: 1.25rem; align-items: start; }
  .games { padding: 1.1rem 1.25rem; }
  .games ol { list-style: none; margin: 0.8rem 0 0; padding: 0; }
  .games li { display: grid; grid-template-columns: 2.6rem minmax(0, 1fr); gap: 0.1rem 0.8rem; padding: 0.6rem 0; border-top: 1px solid var(--rule); }
  .result { grid-row: span 2; font-weight: 650; color: var(--ink-2); font-size: var(--step--1); padding-top: 0.15rem; }
  .result.won { color: var(--good-ink); }
  .result.lost { color: var(--bad-ink); }
  .what { display: flex; gap: 0.6rem; align-items: baseline; justify-content: space-between; }
  .lines { display: flex; flex-wrap: wrap; gap: 0.1rem 0.9rem; }
  .more { font: inherit; font-size: var(--step--1); margin-top: 0.6rem; background: none; border: 1px solid var(--rule-strong); border-radius: var(--radius); color: var(--ink-2); padding: 0.3rem 0.7rem; cursor: pointer; }
  .more:hover { color: var(--ink); border-color: var(--ink-2); }
  .problem { padding: 2rem; max-width: 40rem; }
  .problem p { margin-top: 0.6rem; }

  @media (max-width: 60rem) { .pair { grid-template-columns: minmax(0, 1fr); } }
  @media (max-width: 40rem) {
    th, td { padding: 0.55rem 0.65rem; }
    td, tbody .who { font-size: var(--step-0); }
  }
</style>
