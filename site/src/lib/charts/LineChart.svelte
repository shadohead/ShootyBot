<script lang="ts" module>
  export type LinePoint = {
    /** Game number, or the bucket's date as UTC epoch ms. */
    x: number;
    y: number;
    /** Games behind the point. */
    n?: number;
    /** Per-game view: that single game's own value. */
    raw?: number | null;
  };
  export type LineSeries = { key: string; label: string; color: string; points: LinePoint[] };
</script>

<script lang="ts">
  import { scaleLinear } from 'd3-scale';
  import { line as d3line } from 'd3-shape';

  let {
    series,
    xKind,
    format,
    xTitle = '',
    label,
    height = 300
  }: {
    series: LineSeries[];
    xKind: 'index' | 'date';
    format: (value: number) => string;
    xTitle?: string;
    /** Accessible name of the chart. */
    label: string;
    height?: number;
  } = $props();

  let width = $state(720);
  let active = $state<number | null>(null);

  const dateFormat = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' });
  const longDate = new Intl.DateTimeFormat('en-US', {
    month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC'
  });
  const xText = (x: number, long = false) =>
    xKind === 'date' ? (long ? longDate : dateFormat).format(x) : `Game ${x}`;

  const directLabels = $derived(series.length >= 2 && series.length <= 4);
  const margin = $derived({ top: 12, right: directLabels && width > 520 ? 128 : 16, bottom: 30, left: 46 });
  const inner = $derived({
    w: Math.max(40, width - margin.left - margin.right),
    h: height - margin.top - margin.bottom
  });

  const all = $derived(series.flatMap((s) => s.points));
  const xs = $derived([...new Set(all.map((p) => p.x))].sort((a, b) => a - b));

  const x = $derived.by(() => {
    const lo = xs[0] ?? 0;
    const hi = xs[xs.length - 1] ?? 1;
    const pad = lo === hi ? 1 : 0;
    return scaleLinear().domain([lo - pad, hi + pad]).range([0, inner.w]);
  });

  const y = $derived.by(() => {
    // Single games swing far wider than the moving line, so the scale follows
    // the line and the middle 90% of the single-game values; the rest clip.
    const raws = all.map((p) => p.raw).filter((v): v is number => v != null).sort((a, b) => a - b);
    const values = all.map((p) => p.y);
    if (raws.length) {
      values.push(raws[Math.floor(raws.length * 0.05)], raws[Math.ceil(raws.length * 0.95) - 1]);
    }
    let lo = Math.min(...values);
    let hi = Math.max(...values);
    if (!Number.isFinite(lo)) [lo, hi] = [0, 1];
    if (lo === hi) [lo, hi] = [lo - 1, hi + 1];
    return scaleLinear().domain([lo, hi]).nice(5).range([inner.h, 0]);
  });

  const yTicks = $derived(y.ticks(5));
  const xTicks = $derived.by(() => {
    const count = Math.max(2, Math.min(8, Math.floor(inner.w / 90)));
    if (xKind === 'date') {
      if (xs.length <= count) return xs;
      const step = (xs.length - 1) / (count - 1);
      return [...new Set(Array.from({ length: count }, (_, i) => xs[Math.round(i * step)]))];
    }
    return x.ticks(count).filter((t) => Number.isInteger(t) && t >= (xs[0] ?? 0));
  });

  const path = $derived(
    d3line<LinePoint>()
      .x((p) => x(p.x))
      .y((p) => y(p.y))
  );

  // Direct labels sit at each line's end; when two would touch they are all
  // dropped and the legend carries identity alone.
  const ends = $derived.by(() => {
    if (!directLabels || width <= 520) return [];
    const list = series
      .filter((s) => s.points.length)
      .map((s) => {
        const last = s.points[s.points.length - 1];
        return { key: s.key, label: s.label, value: format(last.y), px: x(last.x), py: y(last.y) };
      })
      .sort((a, b) => a.py - b.py);
    const collide = list.some((e, i) => i > 0 && e.py - list[i - 1].py < 30);
    return collide ? [] : list;
  });

  const readout = $derived.by(() => {
    if (active === null) return null;
    const rows = series
      .map((s) => ({ s, p: s.points.find((p) => p.x === active) }))
      .filter((r): r is { s: LineSeries; p: LinePoint } => r.p !== undefined);
    return rows.length ? { x: active, px: x(active), rows } : null;
  });

  function nearest(clientX: number, target: SVGElement) {
    const box = target.getBoundingClientRect();
    const at = x.invert(clientX - box.left - margin.left);
    let best: number | null = null;
    for (const v of xs) if (best === null || Math.abs(v - at) < Math.abs(best - at)) best = v;
    active = best;
  }

  function onKey(event: KeyboardEvent) {
    if (!xs.length) return;
    const i = active === null ? -1 : xs.indexOf(active);
    if (event.key === 'ArrowRight') active = xs[Math.min(xs.length - 1, i + 1)];
    else if (event.key === 'ArrowLeft') active = xs[Math.max(0, i === -1 ? xs.length - 1 : i - 1)];
    else if (event.key === 'Home') active = xs[0];
    else if (event.key === 'End') active = xs[xs.length - 1];
    else if (event.key === 'Escape') active = null;
    else return;
    event.preventDefault();
  }
</script>

{#if series.length >= 2}
  <ul class="legend small">
    {#each series as s (s.key)}
      <li><span class="key" style:background={s.color}></span>{s.label}</li>
    {/each}
  </ul>
{/if}

<div class="plot" bind:clientWidth={width}>
  <!-- The plot is read with the pointer or the arrow keys, so it takes focus and key events. -->
  <!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
  <svg
    {width}
    {height}
    role="img"
    aria-label="{label}. Use the arrow keys to read values."
    tabindex="0"
    onpointermove={(e) => nearest(e.clientX, e.currentTarget)}
    onpointerleave={() => (active = null)}
    onkeydown={onKey}
    onblur={() => (active = null)}
  >
    <defs>
      <clipPath id="plot-clip-{label.length}-{series.length}">
        <rect x="-4" y="-4" width={inner.w + 8} height={inner.h + 8} />
      </clipPath>
    </defs>
    <g transform="translate({margin.left},{margin.top})">
      {#each yTicks as t (t)}
        <line class="grid" x1="0" x2={inner.w} y1={y(t)} y2={y(t)} />
        <text class="tick num" x="-8" y={y(t)} dy="0.32em" text-anchor="end">{format(t)}</text>
      {/each}
      <line class="axis" x1="0" x2={inner.w} y1={inner.h} y2={inner.h} />
      {#each xTicks as t (t)}
        <text class="tick num" x={x(t)} y={inner.h + 18} text-anchor="middle">
          {xKind === 'date' ? dateFormat.format(t) : t}
        </text>
      {/each}
      {#if xTitle}
        <text class="tick" x={inner.w} y={inner.h + 18} text-anchor="end" dx="0" dy="-26">{xTitle}</text>
      {/if}

      <g clip-path="url(#plot-clip-{label.length}-{series.length})">
        {#each series as s (s.key)}
          {#each s.points as p (p.x)}
            {#if p.raw != null}
              <circle class="raw" cx={x(p.x)} cy={y(p.raw)} r="2.25" fill={s.color} />
            {/if}
          {/each}
        {/each}
        {#each series as s (s.key)}
          {#if s.points.length > 1}
            <path class="line" d={path(s.points)} stroke={s.color} />
          {/if}
          {#if s.points.length}
            {@const last = s.points[s.points.length - 1]}
            <circle class="end" cx={x(last.x)} cy={y(last.y)} r="4" fill={s.color} />
          {/if}
        {/each}
      </g>

      {#each ends as e (e.key)}
        <text class="endlabel" x={e.px + 10} y={e.py} dy="-0.15em">
          <tspan class="endvalue num">{e.value}</tspan>
          <tspan x={e.px + 10} dy="1.15em" class="endname">{e.label}</tspan>
        </text>
      {/each}

      {#if readout}
        <line class="cross" x1={readout.px} x2={readout.px} y1="0" y2={inner.h} />
        {#each readout.rows as r (r.s.key)}
          <circle class="hit" cx={readout.px} cy={y(r.p.y)} r="5" fill={r.s.color} />
        {/each}
      {/if}
    </g>
  </svg>

  {#if readout}
    <div
      class="tooltip small"
      class:flip={readout.px + margin.left > width * 0.6}
      style:left="{readout.px + margin.left}px"
      role="status"
    >
      <p class="when">{xText(readout.x, true)}</p>
      {#each readout.rows as r (r.s.key)}
        <p class="rowline">
          <span class="key" style:background={r.s.color}></span>
          <strong class="num">{format(r.p.y)}</strong>
          <span class="muted">{r.s.label}</span>
        </p>
        <p class="muted sub">
          {#if r.p.raw != null}this game {format(r.p.raw)}, {/if}{r.p.n ?? 1}
          {(r.p.n ?? 1) === 1 ? 'game' : xKind === 'index' ? 'game average' : 'games'}
        </p>
      {/each}
    </div>
  {/if}
</div>

<style>
  .legend { display: flex; flex-wrap: wrap; gap: 0.3rem 1.1rem; list-style: none; margin: 0 0 0.6rem; padding: 0; color: var(--ink-2); }
  .legend li { display: flex; align-items: center; gap: 0.4rem; }
  .key { display: inline-block; width: 0.9rem; height: 2px; border-radius: 1px; flex: none; }
  .plot { position: relative; width: 100%; }
  svg { display: block; touch-action: pan-y; }
  svg:focus-visible { outline: 2px solid var(--focus); outline-offset: 2px; }
  .grid { stroke: var(--rule); stroke-width: 1; }
  .axis { stroke: var(--rule-strong); stroke-width: 1; }
  .tick { fill: var(--ink-2); font-size: 12px; }
  .line { fill: none; stroke-width: 2; stroke-linejoin: round; stroke-linecap: round; }
  .raw { opacity: 0.32; }
  .end, .hit { stroke: var(--surface); stroke-width: 2; }
  .endvalue { fill: var(--ink); font-weight: 650; font-size: 13px; }
  .endname { fill: var(--ink-2); font-size: 12px; }
  .cross { stroke: var(--rule-strong); stroke-width: 1; }
  .tooltip {
    position: absolute;
    top: 0.25rem;
    transform: translateX(0.75rem);
    background: var(--surface-2);
    border: 1px solid var(--rule-strong);
    border-radius: var(--radius);
    padding: 0.5rem 0.7rem;
    pointer-events: none;
    min-width: 9.5rem;
    z-index: 2;
  }
  .tooltip.flip { transform: translateX(calc(-100% - 0.75rem)); }
  .tooltip p { white-space: nowrap; }
  .when { color: var(--ink-2); margin-bottom: 0.3rem; }
  .rowline { display: flex; align-items: center; gap: 0.4rem; }
  .rowline strong { font-size: var(--step-0); }
  .sub { padding-left: 1.3rem; }
</style>
