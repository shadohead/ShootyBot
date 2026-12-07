"""Run all pyplot work serially and reuse recent card PNGs."""

import asyncio
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO


_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='chart')
_MAX_CHARTS = 24
_MAX_CHART_BYTES = 4 * 1024 * 1024
_pngs = OrderedDict()
_png_bytes = 0


async def render(fn, *args):
    """Run blocking chart work off the event loop on the sole chart worker."""
    return await asyncio.get_running_loop().run_in_executor(_executor, fn, *args)


def _render_cached(key, fn, args):
    # Keep the lookup and insertion on the worker too, so concurrent misses
    # for the same state only render once.
    global _png_bytes
    if key in _pngs:
        _pngs.move_to_end(key)
        return BytesIO(_pngs[key])
    chart = fn(*args)
    if chart is None:
        return None
    with chart:
        png = chart.getvalue()
    if len(png) <= _MAX_CHART_BYTES:
        while (len(_pngs) >= _MAX_CHARTS
               or _png_bytes + len(png) > _MAX_CHART_BYTES):
            _, oldest = _pngs.popitem(last=False)
            _png_bytes -= len(oldest)
        _pngs[key] = png
        _png_bytes += len(png)
    return BytesIO(png)


async def render_cached(key, fn, *args):
    """Return a fresh buffer for a card with a stable state and data key."""
    if key is None:
        return await render(fn, *args)
    return await render(_render_cached, key, fn, args)
