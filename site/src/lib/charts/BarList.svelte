<script lang="ts" module>
  export type Tone = 'measure' | 'context' | 'neg';
  export type Cell = string | { text: string; tone?: 'good' | 'bad' | 'muted' };
  export type BarRow = {
    key: string;
    label: string;
    /** Smaller line under the label. */
    detail?: string;
    /** Drives the bar; null draws no bar. */
    value: number | null;
    /** The value as text, set at the bar's tip. */
    display: string;
    tone?: Tone;
    /** Entity colour shown as a dot before the label. */
    swatch?: string;
    cols?: Cell[];
    href?: string;
    /** A section heading row: label only. */
    heading?: boolean;
    /** Text in place of the bar (for example "completely separates"). */
    note?: string;
  };
</script>

<script lang="ts">
  let {
    rows,
    columns = [],
    valueHeader = '',
    labelHeader = '',
    max = undefined,
    reference = undefined,
    legend = [],
    caption
  }: {
    rows: BarRow[];
    columns?: string[];
    valueHeader?: string;
    labelHeader?: string;
    /** Upper end of the bar scale; defaults to the largest value shown. */
    max?: number;
    /** A comparison level (the overall value) marked on every row's track. */
    reference?: { value: number; label: string };
    /** What each bar colour means; shown only when given. */
    legend?: { tone: Tone; label: string }[];
    caption: string;
  } = $props();

  const values = $derived(
    rows.filter((r) => !r.heading && r.value !== null).map((r) => r.value as number)
  );
  const hi = $derived(Math.max(max ?? 0, 0, reference?.value ?? 0, ...values));
  const lo = $derived(Math.min(0, reference?.value ?? 0, ...values));
  const span = $derived(hi - lo || 1);
  const referenceAt = $derived(reference ? ((reference.value - lo) / span) * 100 : null);
  const zero = $derived(((0 - lo) / span) * 100);

  function geometry(value: number) {
    const at = ((value - lo) / span) * 100;
    return { left: Math.min(at, zero), width: Math.abs(at - zero), negative: value < 0 };
  }
  const cell = (c: Cell) => (typeof c === 'string' ? { text: c, tone: undefined } : c);
  // Labels take the width of their text up to a cap and wrap past it, the
  // supporting columns take exactly their content, and the bar gets the rest.
  const template = $derived(
    `fit-content(18rem) minmax(7.5rem, 1fr)${' max-content'.repeat(columns.length)}`
  );
</script>

<div class="wrap">
  {#if legend.length || reference}
    <ul class="legend small">
      {#each legend as entry (entry.label)}
        <li><span class="box tone-{entry.tone}"></span>{entry.label}</li>
      {/each}
      {#if reference}<li><span class="mark"></span>{reference.label}</li>{/if}
    </ul>
  {/if}
  <!-- The table is laid out as a grid, and a table whose display changes can
       drop out of the accessibility tree; the explicit roles keep it a table. -->
  <!-- svelte-ignore a11y_no_redundant_roles -->
  <table class="bars" class:signed={lo < 0} role="table" style:grid-template-columns={template}>
    <caption class="visually-hidden">{caption}</caption>
    <thead role="rowgroup">
      <tr role="row">
        <th scope="col" role="columnheader" class="label">{labelHeader}</th>
        <th scope="col" role="columnheader" class="bar">{valueHeader}</th>
        {#each columns as name (name)}
          <th scope="col" role="columnheader" class="col">{name}</th>
        {/each}
      </tr>
    </thead>
    <tbody role="rowgroup">
      {#each rows as row (row.key)}
        {#if row.heading}
          <tr class="heading" role="row">
            <th scope="colgroup" role="columnheader" colspan={columns.length + 2}>{row.label}</th>
          </tr>
        {:else}
          {@const g = row.value === null ? null : geometry(row.value)}
          <tr class="row tone-{row.tone ?? 'measure'}" role="row">
            <th scope="row" role="rowheader" class="label">
              <span class="name">
                {#if row.swatch}<span class="swatch" style:background={row.swatch}></span>{/if}
                {#if row.href}<a href={row.href}>{row.label}</a>{:else}{row.label}{/if}
              </span>
              {#if row.detail}<span class="detail">{row.detail}</span>{/if}
            </th>
            <td class="bar" role="cell">
              <div class="track">
                {#if referenceAt !== null && !row.note}
                  <span class="reference" style:left="{referenceAt}%"></span>
                {/if}
                {#if row.note}
                  <span class="note">{row.note}</span>
                {:else if g}
                  <span
                    class="fill"
                    class:negative={g.negative}
                    style:left="{g.left}%"
                    style:width="{g.width}%"
                  ></span>
                  <span
                    class="tip num"
                    class:negative={g.negative}
                    style:left={g.negative ? undefined : `${g.left + g.width}%`}
                    style:right={g.negative ? `${100 - g.left}%` : undefined}>{row.display}</span
                  >
                {:else}
                  <span class="note">{row.display}</span>
                {/if}
              </div>
            </td>
            {#each columns as name, i (name)}
              {@const c = cell(row.cols?.[i] ?? '')}
              <td class="col num {c.tone ?? ''}" role="cell" data-label={name}>{c.text}</td>
            {/each}
          </tr>
        {/if}
      {/each}
    </tbody>
  </table>
</div>

<style>
  .wrap { container-type: inline-size; }
  .legend { display: flex; flex-wrap: wrap; gap: 0.3rem 1.1rem; list-style: none; margin: 0 0 0.7rem; padding: 0; color: var(--ink-2); }
  .legend li { display: flex; align-items: center; gap: 0.4rem; }
  .box { width: 0.9rem; height: 0.5rem; border-radius: 0 3px 3px 0; background: var(--measure); }
  .box.tone-context { background: var(--context); }
  .box.tone-neg { background: var(--neg); }
  .mark { width: 1px; height: 0.9rem; background: var(--ink-2); margin: 0 0.4rem; }
  .reference { position: absolute; top: -0.15rem; bottom: -0.15rem; width: 1px; background: var(--ink-2); opacity: 0.7; }
  /* A grid rather than table layout, so a long label wraps instead of pushing
     the numbers out of the card; every row shares the table's columns. */
  table { display: grid; width: 100%; }
  thead, tbody { display: contents; }
  tr { display: grid; grid-template-columns: subgrid; grid-column: 1 / -1; align-items: center; }
  tr.heading th { grid-column: 1 / -1; }
  thead th {
    font-weight: 500;
    font-size: var(--step--1);
    color: var(--ink-2);
    text-align: right;
    padding: 0 0 0.4rem 1rem;
    white-space: nowrap;
  }
  thead th.label, thead th.bar { text-align: left; padding-left: 0; }
  tbody tr.row { border-top: 1px solid var(--rule); }
  tr.heading th {
    text-align: left;
    padding: 1.1rem 0 0.35rem;
    font-variation-settings: 'wdth' 78;
    font-weight: 700;
    font-size: var(--step-1);
  }
  tr.heading:first-child th { padding-top: 0.2rem; }
  th.label {
    text-align: left;
    font-weight: 500;
    padding: 0.55rem 1rem 0.55rem 0;
  }
  .name { display: flex; align-items: baseline; gap: 0.45rem; text-wrap: pretty; }
  .swatch { width: 0.6rem; height: 0.6rem; border-radius: 50%; flex: none; align-self: center; }
  .detail {
    display: block;
    font-weight: 400;
    font-size: var(--step--1);
    color: var(--ink-2);
    white-space: normal;
    min-width: 9rem;
  }
  td.bar { padding: 0.55rem 0; }
  /* The track keeps room at the end for the value set at the bar's tip. */
  .track { position: relative; height: 1.25rem; margin-right: 4.25rem; }
  .signed .track { margin-left: 4.25rem; }
  .fill {
    position: absolute;
    top: 50%;
    height: 10px;
    margin-top: -5px;
    background: var(--measure);
    border-radius: 0 4px 4px 0;
    min-width: 2px;
  }
  .fill.negative { border-radius: 4px 0 0 4px; }
  .tone-context .fill { background: var(--context); }
  .tone-neg .fill { background: var(--neg); }
  .tip {
    position: absolute;
    top: 50%;
    transform: translateY(-50%);
    margin: 0 0.2rem;
    padding: 0 0.25rem;
    font-weight: 600;
    white-space: nowrap;
    /* The value knocks out a reference line that would run through it. */
    background: var(--surface);
    z-index: 1;
  }
  .tone-context .tip { color: var(--ink-2); font-weight: 500; }
  .note { color: var(--ink-2); font-size: var(--step--1); line-height: 1.25rem; white-space: nowrap; }
  td.col {
    text-align: right;
    padding: 0.55rem 0 0.55rem 1rem;
    white-space: nowrap;
    color: var(--ink-2);
  }
  td.col.good { color: var(--good-ink); }
  td.col.bad { color: var(--bad-ink); }
  td.col.muted { color: var(--ink-3); }

  /* Narrow screens: the label and supporting numbers stack around the bar. */
  @container (max-width: 34rem) {
    table { display: block; }
    thead { display: block; position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); }
    tbody tr.row { display: flex; flex-wrap: wrap; gap: 0 1.1rem; padding: 0.6rem 0; }
    th.label, td.bar { flex: 0 0 100%; min-width: 0; padding: 0; }
    td.bar { padding: 0.3rem 0 0.2rem; }
    td.col { padding: 0; text-align: left; font-size: var(--step--1); }
    td.col::before { content: attr(data-label) ' '; color: var(--ink-3); }
    td.col:empty { display: none; }
    tr.heading { display: block; }
    tr.heading th { display: block; }
  }
</style>
