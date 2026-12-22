<script lang="ts">
  import { resolve } from '$app/paths';
  import { ago, dateText, plural } from '#lib/format.js';
  import { describe } from '#lib/squad.js';
  import {
    COMPARE_WINDOW,
    MIN_COVERAGE,
    MIN_GROUP_GAMES,
    MIN_LEVEL_GAMES,
    MIN_POINTS,
    MIN_SETUP_ROUNDS,
    MIN_WARMUP_GAMES,
    RICH_STATS,
    ROLLING_WINDOW,
    SIDE_STATS,
    STATS,
    STAT_KEYS
  } from '#lib/stats/index.js';
  import { href } from '#lib/url.js';

  let { data } = $props();
  const meta = $derived(data.meta!);
  const sync = $derived(meta.sync);
  const needs = (key: (typeof STAT_KEYS)[number]) =>
    SIDE_STATS.has(key) ? 'Round analysis, with sides worked out' : RICH_STATS.has(key) ? 'Round analysis' : 'Scoreboard';
</script>

<svelte:head><title>About the numbers - ShootyBot stats</title></svelte:head>

<div class="page">
  <header>
    <h1>About the numbers</h1>
    <p class="lede">
      Everything here is computed from the squad's own Valorant matches, the same way the ShootyBot
      cards in Discord compute it. This page says where the data comes from, what each stat means and
      how much to trust it.
    </p>
  </header>

  <section aria-labelledby="coverage">
    <h2 id="coverage">What is covered</h2>
    <p>
      Last updated {ago(meta.generated_at)}. A scheduled job asks the Henrik API for each account's
      match history, keeps what it finds, and publishes it as static files. The site makes no requests
      of its own, so opening a page never costs API quota and never waits on Riot.
    </p>
    <div class="card scroll">
      <table class="num">
        <thead>
          <tr>
            <th scope="col" class="left">Player</th>
            <th scope="col" class="left">Accounts</th>
            <th scope="col">Games</th>
            <th scope="col">With rounds</th>
            <th scope="col">Rounds analysed</th>
            <th scope="col" class="left">First game</th>
            <th scope="col" class="left">Latest game</th>
          </tr>
        </thead>
        <tbody>
          {#each meta.members as member (member.id)}
            <tr>
              <th scope="row" class="left"><a href={href(resolve('/player'), { p: member.id })}>{member.name}</a></th>
              <td class="left wrap">{member.accounts.map((a) => a.riot_id).join(', ')}</td>
              <td>{member.games.toLocaleString('en-US')}</td>
              <td>{member.round_games.toLocaleString('en-US')}</td>
              <td>{member.analysed_games.toLocaleString('en-US')}</td>
              <td class="left">{member.first_game ? dateText(member.first_game, meta.timezone, true) : '-'}</td>
              <td class="left">{member.last_game ? dateText(member.last_game, meta.timezone, true) : '-'}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
    <ul>
      <li>
        Henrik only keeps matches that were requested while they were still in a player's recent list,
        so history before an account was first tracked can have holes.
      </li>
      <li>
        The scoreboard stats exist for every game. The round-by-round stats need the full match, which
        is fetched a batch at a time: the last update analysed {plural(sync.analysed, 'match', 'matches')}
        and {sync.pending_analysis.toLocaleString('en-US')} are still waiting{sync.analysis_failed
          ? `, with ${sync.analysis_failed} that could not be fetched`
          : ''}.
      </li>
      <li>
        That update used {plural(sync.requests, 'API request')}. It stays under the limit the API
        reports and leaves room for the Discord bot, which shares the key.
      </li>
    </ul>
  </section>

  <section aria-labelledby="rules">
    <h2 id="rules">How the numbers are made</h2>
    <dl class="rules">
      <div>
        <dt>Ratios come from summed counts</dt>
        <dd>
          A week's headshot % is every headshot that week over every hit, never an average of each
          game's percentage. A short warm-up game cannot swing it.
        </dd>
      </div>
      <div>
        <dt>A dash means not measured</dt>
        <dd>
          Free-for-all deathmatch has no rounds, and Riot publishes no hit or damage breakdown for it,
          so headshot %, ADR, ACS and KAST do not exist there. Nothing is filled in with a zero.
        </dd>
      </div>
      <div>
        <dt>Attack and defense are worked out</dt>
        <dd>
          The match data has no side field. The team that plants in the first half is the first-half
          attacker and the sides swap at the half. An overtime round gets a side only when the spike
          was planted in it.
        </dd>
      </div>
      <div>
        <dt>Every result carries its sample size</dt>
        <dd>
          Nothing is called best, worst, up or down below a minimum: {MIN_GROUP_GAMES} games per group,
          {MIN_LEVEL_GAMES} games to sort a stat into levels, {MIN_POINTS} points for a link,
          {MIN_WARMUP_GAMES} games on each side of a warm-up comparison, and {MIN_SETUP_ROUNDS} rounds
          with {Math.round(MIN_COVERAGE * 100)}% of rounds classified for a formation. Gray bars are
          below the minimum.
        </dd>
      </div>
      <div>
        <dt>Trends compare like with like</dt>
        <dd>
          The per-game line is a moving figure over the latest {ROLLING_WINDOW} games. "Up" and "down"
          compare the latest games with the same number before them, at most {COMPARE_WINDOW} each.
        </dd>
      </div>
      <div>
        <dt>Patterns, not causes</dt>
        <dd>
          A stat that is higher in wins may be a result of winning as much as a reason for it. The
          wording stays at "tends to", and small samples swing a lot.
        </dd>
      </div>
      <div>
        <dt>Formations are a reading of positions</dt>
        <dd>
          Shapes come from where the five players stood at the first kill of a round. The distances
          that decide "together" and "apart" are judgment calls, a "possible lurk" is a position, not
          an intent, and standing close does not mean a trade was possible through a wall.
        </dd>
      </div>
    </dl>
  </section>

  <section aria-labelledby="stats">
    <h2 id="stats">What each stat means</h2>
    <div class="card scroll">
      <table>
        <thead>
          <tr>
            <th scope="col" class="left">Stat</th>
            <th scope="col" class="left">Meaning</th>
            <th scope="col" class="left">Needs</th>
          </tr>
        </thead>
        <tbody>
          {#each STAT_KEYS as key (key)}
            <tr>
              <th scope="row" class="left">{STATS[key].label}</th>
              <td class="left wrap">{describe(STATS[key])}</td>
              <td class="left muted">{needs(key)}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
    <ul>
      <li>KAST counts a trade when a teammate kills the player's killer within 3 seconds.</li>
      <li>Survival counts rounds in which the player never died, whatever else happened in them.</li>
      <li>Multikills are rounds with three or more kills; 2+ kill rounds also count the doubles. Killing yourself is not a kill.</li>
      <li>First death % is how often the player was the round's first kill for the enemy, so lower is better.</li>
      <li>Pistol rounds are the first round of each half; overtime has none.</li>
      <li>A low-buy round is one bought under 2,000 credits, pistol rounds included.</li>
      <li>Days and weeks follow {meta.timezone} time.</li>
    </ul>
  </section>
</div>

<style>
  .page { max-width: 58rem; }
  header { margin-bottom: 2rem; }
  .lede { margin-top: 0.6rem; font-size: var(--step-1); color: var(--ink-2); max-width: 44rem; }
  section { margin-bottom: 2.5rem; }
  section > p { margin-top: 0.6rem; max-width: 44rem; }
  section > ul { margin: 1rem 0 0; padding-left: 1.1rem; max-width: 44rem; color: var(--ink-2); }
  section > ul li + li { margin-top: 0.4rem; }
  .card { margin-top: 1rem; }
  .scroll { overflow-x: auto; }
  table { border-collapse: collapse; width: 100%; }
  th, td { padding: 0.5rem 0.9rem; text-align: right; white-space: nowrap; border-bottom: 1px solid var(--rule); vertical-align: top; }
  thead th { font-size: var(--step--1); font-weight: 500; color: var(--ink-2); background: var(--surface-2); }
  tbody th { font-weight: 600; }
  tbody tr:last-child > * { border-bottom: 0; }
  .left { text-align: left; }
  .wrap { white-space: normal; min-width: 14rem; }
  .rules { margin: 1rem 0 0; display: grid; grid-template-columns: repeat(auto-fit, minmax(17rem, 1fr)); gap: 1.25rem 2rem; }
  .rules dt { font-weight: 650; }
  .rules dd { margin: 0.25rem 0 0; color: var(--ink-2); }
</style>
