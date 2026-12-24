"""Run all drawing serially and reuse recent pictures."""

import asyncio
import logging
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO


_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='chart')
_MAX_CHARTS = 24
_MAX_CHART_BYTES = 4 * 1024 * 1024
_pngs = OrderedDict()
_png_bytes = 0


def warm_up() -> bool:
    """Prime the shared Agg backend, fonts and date axes for all charts.

    The first matplotlib import is slow (tens of seconds on a Pi, reading many
    small modules off the SD card). Running this once at startup moves that
    cost off the first user's click. Blocking: run it on the chart worker.
    Returns whether matplotlib works.
    """
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        from matplotlib.dates import AutoDateLocator

        fig, ax = plt.subplots()
        try:
            ax.xaxis.set_major_locator(AutoDateLocator())
            fig.savefig(BytesIO(), format='png')
        finally:
            plt.close(fig)
        logging.info("Chart renderer warmed up")
        return True
    except Exception as e:  # pragma: no cover - depends on the host env
        logging.info("Chart warm-up skipped (matplotlib unavailable): %s", e)
        return False


async def render(fn, *args):
    """Run blocking chart work off the event loop on the sole chart worker."""
    return await asyncio.get_running_loop().run_in_executor(_executor, fn, *args)


def _size(drawn) -> int:
    return len(drawn) if isinstance(drawn, bytes) else sum(len(p.picture) for p in drawn)


def _handed_out(drawn):
    return BytesIO(drawn) if isinstance(drawn, bytes) else list(drawn)


def _render_cached(key, fn, args):
    # Keep the lookup and insertion on the worker too, so concurrent misses
    # for the same state only render once.
    global _png_bytes
    if key in _pngs:
        _pngs.move_to_end(key)
        return _handed_out(_pngs[key])
    drawn = fn(*args)
    if drawn is None:
        return None
    if isinstance(drawn, BytesIO):
        with drawn:
            drawn = drawn.getvalue()
    size = _size(drawn)
    if size <= _MAX_CHART_BYTES:
        while len(_pngs) >= _MAX_CHARTS or _png_bytes + size > _MAX_CHART_BYTES:
            _, oldest = _pngs.popitem(last=False)
            _png_bytes -= _size(oldest)
        _pngs[key] = drawn
        _png_bytes += size
    return _handed_out(drawn)


async def render_cached(key, fn, *args):
    """Return a card with a stable state and data key: a fresh buffer, or its
    panels (``match_card.Panel``) if ``fn`` cuts it into some."""
    if key is None:
        return await render(fn, *args)
    return await render(_render_cached, key, fn, args)
