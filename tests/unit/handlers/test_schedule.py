"""Schedules at the edges. The ordinary paths run in tests/e2e."""
from datetime import datetime
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
import pytest
import pytz

import handlers.schedule as schedule_module
from handlers.schedule import ScheduledSessions, parse_schedule_time
from tests.unit.test_party_snapshot_recovery import world  # noqa: F401 (fixture)

PACIFIC = pytz.timezone('US/Pacific')


def at(hour, minute, day=10):
    """Freeze "now" at a Pacific time on 10 January 2026."""
    now = PACIFIC.localize(datetime(2026, 1, day, hour, minute))
    clock = Mock(wraps=datetime)
    clock.now = lambda tz=None: now.astimezone(tz)
    return patch.object(schedule_module, 'datetime', clock)


def pacific(epoch):
    return datetime.fromtimestamp(epoch, PACIFIC).strftime('%d %H:%M')


@pytest.mark.parametrize('now, typed, expected', [
    ((19, 0), '8:30 PM', '10 20:30'),
    ((19, 0), '20:30', '10 20:30'),
    ((23, 30), '12:15 AM', '11 00:15'),   # past midnight, not this morning
    ((23, 30), '1 am', '11 01:00'),
])
def test_schedule_times(now, typed, expected):
    with at(*now):
        assert pacific(parse_schedule_time(typed)) == expected


@pytest.mark.parametrize('now, typed, message', [
    ((19, 0), 'later', 'INVALID_TIME'),
    ((19, 0), '99999999999999999999', 'INVALID_TIME'),
    ((19, 0), '6 PM', 'PAST_TIME'),
    ((12, 0), '9 PM', 'TOO_FAR_FUTURE'),
])
def test_schedule_times_that_do_not_work(now, typed, message):
    with at(*now), pytest.raises(ValueError) as caught:
        parse_schedule_time(typed)
    assert str(caught.value) == schedule_module.MESSAGES[message]


@pytest.fixture
def cog(world, monkeypatch):
    monkeypatch.setattr(schedule_module, 'context_manager', world.cm)
    world.bot._party_state_ready = None
    world.channel.send = AsyncMock(return_value=SimpleNamespace(
        id=world.message.id + 1, edit=AsyncMock(), delete=AsyncMock()))
    return ScheduledSessions(world.bot)


async def test_a_long_overdue_schedule_is_dropped_quietly(cog, world):
    world.context.scheduled_for = int(time.time()) - schedule_module.SCHEDULE_GRACE_SECONDS - 60
    await cog.announce_scheduled.coro(cog)
    world.channel.send.assert_not_awaited()
    assert world.context.scheduled_for is None
    assert world.db.get_party_state(123)['scheduled_for'] is None


async def test_a_failed_announcement_is_not_repeated(cog, world):
    world.context.scheduled_for = int(time.time()) - 1
    world.channel.send.side_effect = discord.HTTPException(
        SimpleNamespace(status=500, reason='Oops'), 'down')
    await cog.announce_scheduled.coro(cog)
    await cog.announce_scheduled.coro(cog)
    world.channel.send.assert_awaited_once()
