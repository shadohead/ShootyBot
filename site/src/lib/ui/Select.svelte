<script lang="ts">
  let {
    label,
    value,
    options,
    onchange
  }: {
    label: string;
    value: string;
    options: { value: string; label: string; disabled?: boolean }[];
    onchange: (value: string) => void;
  } = $props();
</script>

<label>
  <span class="small muted">{label}</span>
  <select {value} onchange={(e) => onchange(e.currentTarget.value)}>
    {#each options as option (option.value)}
      <option value={option.value} disabled={option.disabled}>{option.label}</option>
    {/each}
  </select>
</label>

<style>
  label { display: flex; flex-direction: column; gap: 0.2rem; min-width: 0; }
  select {
    font: inherit;
    color: var(--ink);
    background: var(--surface);
    border: 1px solid var(--rule-strong);
    border-radius: var(--radius);
    padding: 0.4rem 1.9rem 0.4rem 0.65rem;
    appearance: none;
    background-image: linear-gradient(45deg, transparent 50%, var(--ink-2) 50%),
      linear-gradient(135deg, var(--ink-2) 50%, transparent 50%);
    background-position: calc(100% - 0.95rem) 55%, calc(100% - 0.65rem) 55%;
    background-size: 0.3rem 0.3rem;
    background-repeat: no-repeat;
    max-width: 100%;
    cursor: pointer;
  }
  select:hover { border-color: var(--ink-2); }
</style>
