<script lang="ts">
  // Opens a prefilled GitHub issue; the roster workflow checks the Riot ID
  // with Henrik and adds the player. Works as a plain form without scripts.
  import { resolve } from '$app/paths';
  import type { MemberMeta } from '#lib/data.js';
  import { checkRequest, ISSUE_TEMPLATE, MAX_NAME } from '#lib/roster.js';
  import { href } from '#lib/url.js';

  let { repository, members }: { repository: string; members: readonly MemberMeta[] } = $props();

  let riotId = $state('');
  let shown = $state('');
  let problem = $state<{ text: string; member?: MemberMeta } | null>(null);
  let sent = $state<string | null>(null);

  function submit(event: SubmitEvent) {
    const check = checkRequest(members, riotId, shown);
    if (!check.ok) {
      event.preventDefault();
      problem = { text: check.problem, member: check.member };
      sent = null;
      return;
    }
    // Send what was checked, the tidied ID and name, not the raw input. The
    // form is read right after this handler, before the state reaches the DOM.
    const fields = (event.currentTarget as HTMLFormElement).elements;
    (fields.namedItem('riot_id') as HTMLInputElement).value = riotId = check.riotId;
    (fields.namedItem('name') as HTMLInputElement).value = shown = check.name;
    (fields.namedItem('title') as HTMLInputElement).value = `Add a player: ${check.riotId}`;
    problem = null;
    sent = check.riotId;
  }
</script>

<section class="card add" id="add-player" aria-labelledby="add-title">
  <div class="text">
    <h2 id="add-title">Add a player</h2>
    <p class="muted">
      Any Riot account can be added. The request opens on GitHub, where you need an account to send it. It
      goes through once someone who maintains this site sends or approves it, and the player's games
      appear about half an hour later.
    </p>
  </div>
  <form
    action="https://github.com/{repository}/issues/new"
    method="get"
    target="_blank"
    rel="noopener"
    novalidate
    onsubmit={submit}
  >
    <input type="hidden" name="template" value={ISSUE_TEMPLATE} />
    <input type="hidden" name="title" value="Add a player: {riotId.trim()}" />
    <label>
      <span class="small muted">Riot ID</span>
      <input
        name="riot_id"
        bind:value={riotId}
        placeholder="Player#NA1"
        autocomplete="off"
        spellcheck="false"
        required
        aria-invalid={problem ? 'true' : undefined}
        aria-describedby="add-status"
        oninput={() => (problem = null)}
      />
    </label>
    <label>
      <span class="small muted">Name to show (optional)</span>
      <input name="name" bind:value={shown} maxlength={MAX_NAME} autocomplete="off" />
    </label>
    <button type="submit">Open the request on GitHub</button>
  </form>
  <p id="add-status" class="status small" aria-live="polite">
    {#if problem}
      <span class="problem">{problem.text}</span>
      {#if problem.member}
        <a href={href(resolve('/player'), { p: problem.member.id })}>See {problem.member.name}'s stats</a>.
      {/if}
    {:else if sent}
      The request for {sent} opened in a new tab. Send it there to add the player.
    {/if}
  </p>
</section>

<style>
  .add { margin-top: 1.25rem; padding: 1.1rem 1.25rem; display: grid; grid-template-columns: minmax(0, 22rem) minmax(0, 1fr); gap: 0.6rem 2rem; align-items: end; }
  .text p { margin-top: 0.35rem; max-width: 34rem; }
  form { display: grid; grid-template-columns: minmax(9rem, 1fr) minmax(9rem, 1fr) auto; gap: 0.75rem; align-items: end; }
  label { display: flex; flex-direction: column; gap: 0.2rem; min-width: 0; }
  input {
    font: inherit;
    color: var(--ink);
    background: var(--surface);
    border: 1px solid var(--rule-strong);
    border-radius: var(--radius);
    padding: 0.4rem 0.65rem;
    min-width: 0;
  }
  input:hover { border-color: var(--ink-2); }
  input[aria-invalid='true'] { border-color: var(--bad-ink); }
  input::placeholder { color: var(--ink-3); }
  button {
    font: inherit;
    font-weight: 600;
    color: var(--ink);
    background: var(--surface-2);
    border: 1px solid var(--ink-2);
    border-radius: var(--radius);
    padding: 0.4rem 0.9rem;
    cursor: pointer;
    white-space: nowrap;
  }
  button:hover { border-color: var(--ink); }
  .status { grid-column: 2; min-height: 1.2em; color: var(--ink-2); }
  .status:empty { display: none; }
  .problem { color: var(--bad-ink); }

  @media (max-width: 60rem) {
    .add { grid-template-columns: minmax(0, 1fr); }
    .status { grid-column: 1; }
  }
  @media (max-width: 40rem) {
    form { grid-template-columns: minmax(0, 1fr); }
    button { justify-self: start; }
  }
</style>
