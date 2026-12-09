<script lang="ts">
  let { values, label, width = 96, height = 24 }: { values: number[]; label: string; width?: number; height?: number } = $props();

  const d = $derived.by(() => {
    if (values.length < 2) return '';
    const lo = Math.min(...values);
    const hi = Math.max(...values);
    const span = hi - lo || 1;
    return values
      .map((v, i) => {
        const px = 2 + (i / (values.length - 1)) * (width - 8);
        const py = 3 + (1 - (v - lo) / span) * (height - 6);
        return `${i ? 'L' : 'M'}${px.toFixed(1)},${py.toFixed(1)}`;
      })
      .join('');
  });
  const end = $derived.by(() => {
    if (values.length < 2) return null;
    const lo = Math.min(...values);
    const span = Math.max(...values) - lo || 1;
    return { x: width - 6, y: 3 + (1 - (values[values.length - 1] - lo) / span) * (height - 6) };
  });
</script>

{#if d && end}
  <svg {width} {height} role="img" aria-label={label}>
    <path {d} />
    <circle cx={end.x} cy={end.y} r="2.5" />
  </svg>
{:else}
  <span class="muted small">-</span>
{/if}

<style>
  svg { display: block; }
  path { fill: none; stroke: var(--context); stroke-width: 1.5; stroke-linejoin: round; stroke-linecap: round; }
  circle { fill: var(--measure); }
</style>
