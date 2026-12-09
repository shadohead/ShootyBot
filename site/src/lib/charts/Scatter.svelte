<script lang="ts">
  import { scaleLinear } from 'd3-scale';

  let {
    points,
    slope = null,
    intercept = null,
    clearTrend = false,
    xTitle,
    yTitle,
    formatX,
    formatY,
    unit,
    label,
    height = 340
  }: {
    points: [number, number][];
    slope?: number | null;
    intercept?: number | null;
    /** Whether the fitted line shows a link at least weak; otherwise it is gray. */
    clearTrend?: boolean;
    xTitle: string;
    yTitle: string;
    formatX: (v: number) => string;
    formatY: (v: number) => string;
    /** What one point is: 'game' or 'day'. */
    unit: string;
    label: string;
    height?: number;
  } = $props();

  let width = $state(720);
  let active = $state<number | null>(null);

  const margin = { top: 30, right: 18, bottom: 44, left: 52 };
  const inner = $derived({ w: Math.max(40, width - margin.left - margin.right), h: height - margin.top - margin.bottom });

  function scale(values: number[], range: [number, number]) {
    let lo = Math.min(...values);
    let hi = Math.max(...values);
    if (!Number.isFinite(lo)) [lo, hi] = [0, 1];
    if (lo === hi) [lo, hi] = [lo - 1, hi + 1];
    return scaleLinear().domain([lo, hi]).nice(5).range(range);
  }
  const x = $derived(scale(points.map((p) => p[0]), [0, inner.w]));
  const y = $derived(scale(points.map((p) => p[1]), [inner.h, 0]));

  const fit = $derived.by(() => {
    if (slope === null || intercept === null) return null;
    const [x0, x1] = x.domain();
    return { x1: x(x0), y1: y(slope * x0 + intercept), x2: x(x1), y2: y(slope * x1 + intercept) };
  });

  function nearest(event: PointerEvent) {
    const box = (event.currentTarget as SVGElement).getBoundingClientRect();
    const px = event.clientX - box.left - margin.left;
    const py = event.clientY - box.top - margin.top;
    let best = -1;
    let bestD = 28 * 28;
    points.forEach((p, i) => {
      const d = (x(p[0]) - px) ** 2 + (y(p[1]) - py) ** 2;
      if (d < bestD) [best, bestD] = [i, d];
    });
    active = best === -1 ? null : best;
  }
  function onKey(event: KeyboardEvent) {
    if (!points.length) return;
    if (event.key === 'ArrowRight') active = Math.min(points.length - 1, (active ?? -1) + 1);
    else if (event.key === 'ArrowLeft') active = Math.max(0, (active ?? points.length) - 1);
    else if (event.key === 'Escape') active = null;
    else return;
    event.preventDefault();
  }
</script>

<div class="plot" bind:clientWidth={width}>
  <!-- The plot is read with the pointer or the arrow keys, so it takes focus and key events. -->
  <!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
  <svg
    {width}
    {height}
    role="img"
    aria-label="{label}. Use the arrow keys to read points."
    tabindex="0"
    onpointermove={nearest}
    onpointerleave={() => (active = null)}
    onkeydown={onKey}
    onblur={() => (active = null)}
  >
    <clipPath id="scatter-clip"><rect x="0" y="0" width={inner.w} height={inner.h} /></clipPath>
    <g transform="translate({margin.left},{margin.top})">
      {#each y.ticks(5) as t (t)}
        <line class="grid" x1="0" x2={inner.w} y1={y(t)} y2={y(t)} />
        <text class="tick num" x="-8" y={y(t)} dy="0.32em" text-anchor="end">{formatY(t)}</text>
      {/each}
      {#each x.ticks(Math.max(2, Math.floor(inner.w / 90))) as t (t)}
        <text class="tick num" x={x(t)} y={inner.h + 18} text-anchor="middle">{formatX(t)}</text>
      {/each}
      <line class="axis" x1="0" x2={inner.w} y1={inner.h} y2={inner.h} />
      <text class="title" x={inner.w / 2} y={inner.h + 38} text-anchor="middle">{xTitle}</text>
      <text class="title" x="-40" y="-14" text-anchor="start">{yTitle}</text>
      {#if fit}
        <line class="fit" class:clear={clearTrend} clip-path="url(#scatter-clip)" {...fit} />
      {/if}
      {#each points as p, i (i)}
        <circle class="dot" class:on={i === active} cx={x(p[0])} cy={y(p[1])} r="4" />
      {/each}
    </g>
  </svg>
  {#if active !== null && points[active]}
    {@const p = points[active]}
    <div
      class="tooltip small"
      class:flip={x(p[0]) + margin.left > width * 0.6}
      style:left="{x(p[0]) + margin.left}px"
      style:top="{y(p[1]) + margin.top}px"
      role="status"
    >
      <p class="muted">One {unit}</p>
      <p><strong class="num">{formatX(p[0])}</strong> <span class="muted">{xTitle}</span></p>
      <p><strong class="num">{formatY(p[1])}</strong> <span class="muted">{yTitle}</span></p>
    </div>
  {/if}
</div>

<style>
  .plot { position: relative; width: 100%; padding-top: 0.6rem; }
  svg { display: block; touch-action: pan-y; overflow: visible; }
  svg:focus-visible { outline: 2px solid var(--focus); outline-offset: 2px; }
  .grid { stroke: var(--rule); }
  .axis { stroke: var(--rule-strong); }
  .tick, .title { fill: var(--ink-2); font-size: 12px; }
  .dot { fill: var(--measure); stroke: var(--surface); stroke-width: 2; opacity: 0.85; }
  .dot.on { opacity: 1; stroke: var(--ink); }
  .fit { stroke: var(--context); stroke-width: 2; stroke-linecap: round; }
  .fit.clear { stroke: var(--trend); }
  .tooltip {
    position: absolute;
    transform: translate(0.75rem, -50%);
    background: var(--surface-2);
    border: 1px solid var(--rule-strong);
    border-radius: var(--radius);
    padding: 0.45rem 0.65rem;
    pointer-events: none;
    white-space: nowrap;
    z-index: 2;
  }
  .tooltip.flip { transform: translate(calc(-100% - 0.75rem), -50%); }
</style>
