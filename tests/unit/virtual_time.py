"""A clock for tests of code that waits: hours of pauses pass in milliseconds.

``asyncio.sleep`` inside :meth:`VirtualTime.run` moves this clock instead of
waiting, and everyone who waits wakes in the right order. Work for a thread
runs in place, so no time passes while it is busy.
"""

import asyncio
import heapq
from datetime import datetime, timedelta, timezone
from itertools import count
from unittest.mock import patch

_real_sleep = asyncio.sleep


async def _in_place(function, *args, **kwargs):
    return function(*args, **kwargs)


class VirtualTime:
    def __init__(self, start=datetime(2026, 1, 1, tzinfo=timezone.utc)):
        self.start = self.now = start
        self._sleepers = []
        self._order = count()

    @property
    def seconds(self):
        return (self.now - self.start).total_seconds()

    async def sleep(self, delay, result=None):
        if delay <= 0:
            await _real_sleep(0)
            return result
        woken = asyncio.get_running_loop().create_future()
        heapq.heappush(self._sleepers,
                       (self.now + timedelta(seconds=delay), next(self._order), woken))
        await woken
        return result

    def patches(self, *modules):
        """Make ``modules`` (named by their import path) read this clock."""
        clock = self

        class Now(datetime):
            @classmethod
            def now(cls, tz=None):
                return clock.now.astimezone(tz) if tz else clock.now.replace(tzinfo=None)
        return [patch(f'{module}.datetime', Now) for module in modules]

    async def run(self, work, *modules):
        """Await ``work`` on this clock and return its result."""
        patches = self.patches(*modules) + [patch('asyncio.sleep', self.sleep),
                                            patch('asyncio.to_thread', _in_place)]
        for p in patches:
            p.start()
        try:
            task = asyncio.ensure_future(work)
            while not task.done():
                # Once everyone is waiting, jump to the next one to wake up.
                for _ in range(20):
                    await _real_sleep(0)
                if not task.done() and self._sleepers:
                    self.now, _, woken = heapq.heappop(self._sleepers)
                    if not woken.done():
                        woken.set_result(None)
            return task.result()
        finally:
            for p in patches:
                p.stop()
