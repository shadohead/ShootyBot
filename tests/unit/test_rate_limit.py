"""The client's own pacing, watched over simulated minutes."""

import asyncio
from datetime import timedelta

import pytest

from tests.unit.virtual_time import VirtualTime
from valorant_client import ValorantClient


@pytest.fixture
def client():
    client = ValorantClient()
    client.rate_limit.requests_per_minute = 5
    return client


def busiest_minute(times):
    return max(sum(1 for t in times if start <= t < start + timedelta(seconds=60))
               for start in times)


async def test_waiting_requests_count_from_when_they_go_out(client):
    """A request that waited used to be recorded at the time it began to wait,
    so the minute after a full one let twice the limit through."""
    clock, sent = VirtualTime(), []

    async def one_after_another():
        for _ in range(23):
            await client._check_rate_limit()
            sent.append(clock.now)
    await clock.run(one_after_another(), 'api_clients')

    assert busiest_minute(sent) == 5
    assert 240 <= clock.seconds < 245       # five a minute, and no slower


async def test_requests_that_wait_together_do_not_leave_together(client):
    clock, sent = VirtualTime(), []

    async def one():
        await client._check_rate_limit()
        sent.append(clock.now)

    async def all_at_once():
        await asyncio.gather(*(one() for _ in range(12)))
    await clock.run(all_at_once(), 'api_clients')

    assert busiest_minute(sent) == 5
    assert 120 <= clock.seconds < 125
