"""Clicks and schedules at the edges. The ordinary paths run in tests/e2e."""
from datetime import datetime
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
import pytest
import pytz

import handlers.party_controls as controls_module
import setup_view
from handlers.party_controls import PartyControls, parse_schedule_time
from tests.layouts import last_shown, shown
from tests.unit.test_party_snapshot_recovery import world  # noqa: F401 (fixture)

PACIFIC = pytz.timezone('US/Pacific')


def at(hour, minute, day=10):
    """Freeze "now" at a Pacific time on 10 January 2026."""
    now = PACIFIC.localize(datetime(2026, 1, day, hour, minute))
    clock = Mock(wraps=datetime)
    clock.now = lambda tz=None: now.astimezone(tz)
    return patch.object(controls_module, 'datetime', clock)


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
    assert str(caught.value) == controls_module.MESSAGES[message]


@pytest.fixture
def cog(world, monkeypatch):
    monkeypatch.setattr(controls_module, 'context_manager', world.cm)
    world.bot._party_state_ready = None
    world.channel.send = AsyncMock(return_value=SimpleNamespace(
        id=world.message.id + 1, edit=AsyncMock(), delete=AsyncMock()))
    return PartyControls(world.bot)


def click(w, user, message=None):
    done = []
    response = SimpleNamespace(is_done=lambda: bool(done))
    for name in ('defer', 'edit_message', 'send_message', 'send_modal'):
        setattr(response, name, AsyncMock(side_effect=lambda *a, **k: done.append(1)))
    return SimpleNamespace(channel_id=123, channel=w.channel, guild=None, user=user, client=w.bot,
                           message=message or w.message, response=response,
                           followup=SimpleNamespace(send=AsyncMock()),
                           edit_original_response=AsyncMock())


async def test_a_change_survives_an_expired_click(cog, world):
    """The queue is saved and its post updated even when Discord refuses the reply."""
    interaction = click(world, world.people[2])
    interaction.response.edit_message.side_effect = discord.NotFound(
        SimpleNamespace(status=404, reason='Not Found'), 'Unknown interaction')
    await cog.handle_button(interaction, 'join', 'live')
    assert world.db.get_party_state(123)['soloq'] == [2]
    assert 'Player2' in last_shown(world.message)


async def test_a_card_from_another_session_changes_nothing(cog, world):
    interaction = click(world, world.people[2], SimpleNamespace(
        id=5, flags=SimpleNamespace(ephemeral=False)))
    await cog.handle_button(interaction, 'join', 'previous')
    assert world.context.get_unique_user_count() == 0
    assert 'over' in shown(interaction.response.edit_message.call_args.kwargs['view'])
    interaction.followup.send.assert_awaited_once()


async def test_leaving_takes_guests_and_ready_along(cog, world):
    user = world.people[1]
    for action in ('ready', 'guest', 'leave'):
        await cog.handle_button(click(world, user), action, 'live')
    state = world.db.get_party_state(123)
    assert (state['soloq'], state['ready'], state['plus_ones']) == ([], [], {})


async def test_schedule_form_opens_while_the_queue_is_busy(cog, world):
    interaction = click(world, world.people[1])
    async with controls_module.party_message_lock(world.context):
        await cog.handle_panel(interaction, 'schedule', 'live', [])
    interaction.response.send_modal.assert_awaited_once()
    interaction.response.defer.assert_not_awaited()


async def test_a_long_overdue_schedule_is_dropped_quietly(cog, world):
    world.context.scheduled_for = int(time.time()) - controls_module.SCHEDULE_GRACE_SECONDS - 60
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


async def test_setup_controls_need_manage_channels(world, monkeypatch):
    monkeypatch.setattr(setup_view, 'context_manager', world.cm)
    interaction = click(world, world.people[1])
    interaction.permissions = SimpleNamespace(manage_channels=False)
    before = world.context.get_party_max_size()
    size = setup_view.SetupSize(5)
    size.item._values = ['9']
    await size.callback(interaction)
    await setup_view.SetupGame().callback(interaction)
    assert world.context.get_party_max_size() == before
    interaction.response.send_modal.assert_not_awaited()
    assert interaction.response.send_message.await_count == 2
