<script lang="ts">
  let {
    label,
    options,
    selected,
    onchange,
    min = 0,
    max = Infinity
  }: {
    label: string;
    options: { value: string; label: string; swatch?: string; detail?: string }[];
    selected: string[];
    onchange: (selected: string[]) => void;
    /** Selections cannot drop below this many, or rise above max. */
    min?: number;
    max?: number;
  } = $props();

  function toggle(value: string) {
    const on = selected.includes(value);
    if (on && selected.length <= min) return;
    if (!on && selected.length >= max) return;
    // Keep the options' own order, whatever order they were picked in.
    const next = new Set(on ? selected.filter((v) => v !== value) : [...selected, value]);
    onchange(options.map((o) => o.value).filter((v) => next.has(v)));
  }
</script>

<fieldset>
  <legend class="small muted">{label}</legend>
  <div class="row">
    {#each options as option (option.value)}
      {@const on = selected.includes(option.value)}
      <button
        type="button"
        aria-pressed={on}
        disabled={(on && selected.length <= min) || (!on && selected.length >= max)}
        onclick={() => toggle(option.value)}
      >
        {#if option.swatch}<span class="swatch" style:background={option.swatch}></span>{/if}
        {option.label}
        {#if option.detail}<span class="detail small">{option.detail}</span>{/if}
      </button>
    {/each}
  </div>
</fieldset>

<style>
  fieldset { border: 0; margin: 0; padding: 0; min-width: 0; }
  legend { padding: 0; margin-bottom: 0.2rem; }
  .row { display: flex; flex-wrap: wrap; gap: 0.4rem; }
  button {
    font: inherit;
    display: inline-flex;
    align-items: center;
    gap: 0.4rem;
    color: var(--ink-2);
    background: var(--surface);
    border: 1px solid var(--rule-strong);
    border-radius: 999px;
    padding: 0.3rem 0.8rem;
    cursor: pointer;
  }
  button:hover:not(:disabled) { border-color: var(--ink-2); color: var(--ink); }
  button[aria-pressed='true'] { color: var(--ink); background: var(--surface-2); border-color: var(--ink-2); font-weight: 600; }
  button:disabled { cursor: default; }
  button:disabled:not([aria-pressed='true']) { opacity: 0.45; }
  .swatch { width: 0.6rem; height: 0.6rem; border-radius: 50%; }
  button:not([aria-pressed='true']) .swatch { opacity: 0.35; }
  .detail { color: var(--ink-3); font-weight: 400; }
</style>
