<script lang="ts">
  import type { Career } from '#lib/views/player.js';

  let { career, caption }: { career: Career; caption: string } = $props();
</script>

<div class="scroll">
  <table class="num">
    <caption class="visually-hidden">{caption}</caption>
    <thead>
      <tr>
        <th scope="col" class="what"><span class="visually-hidden">Stat</span></th>
        {#each career.columns as column (column.mode)}
          <th scope="col">{column.label}</th>
        {/each}
      </tr>
    </thead>
    {#each career.sections as section (section.key)}
      <tbody>
        <tr class="section">
          <th scope="colgroup" colspan={career.columns.length + 1}>
            <span class="display">{section.title}</span>
            {#if section.note}<span class="small muted note">{section.note}</span>{/if}
          </th>
        </tr>
        {#each section.rows as row (row.key)}
          <tr>
            <th scope="row" class="what">
              {row.label}
              {#if row.hint}<span class="small muted hint">{row.hint}</span>{/if}
            </th>
            {#each row.cells as cell, i (career.columns[i].mode)}
              <td class:none={cell === '-'}>{cell}</td>
            {/each}
          </tr>
        {/each}
      </tbody>
    {/each}
  </table>
</div>

<style>
  .scroll { overflow-x: auto; }
  table { border-collapse: collapse; width: 100%; }
  th, td { padding: 0.45rem 0.9rem; text-align: right; white-space: nowrap; border-bottom: 1px solid var(--rule); }
  thead th { font-size: var(--step--1); font-weight: 500; color: var(--ink-2); background: var(--surface-2); position: sticky; top: 0; }
  .what { text-align: left; font-weight: 500; position: sticky; left: 0; background: var(--surface); white-space: normal; min-width: 11rem; }
  thead .what { background: var(--surface-2); }
  .hint { display: block; font-weight: 400; max-width: 22rem; }
  .section th { text-align: left; padding-top: 1.4rem; border-bottom-color: var(--rule-strong); position: sticky; left: 0; }
  .section .display { font-size: var(--step-1); }
  .note { margin-left: 0.7rem; font-weight: 400; white-space: normal; }
  td.none { color: var(--ink-3); }
  tbody tr:not(.section):hover > * { background: var(--surface-2); }
  @media (max-width: 40rem) {
    th, td { padding: 0.4rem 0.6rem; }
    .what { min-width: 8.5rem; }
    .hint { display: none; }
    .note { display: block; margin: 0.15rem 0 0; max-width: calc(100vw - 4.5rem); }
  }
</style>
