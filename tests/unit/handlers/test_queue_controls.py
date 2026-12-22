"""The settings panel at the edges. The ordinary paths run in tests/e2e."""
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

import handlers.queue_controls as controls_module
import setup_view
from handlers.queue_controls import QueueControls
from handlers.reaction_handler import party_lock
from tests.layouts import shown
from tests.unit.test_party_snapshot_recovery import world  # noqa: F401 (fixture)


class Person(SimpleNamespace):
    def __init__(self, uid, name):
        super().__init__(id=uid, name=name, display_name=name, bot=False)

    def __hash__(self):
        return self.id


@pytest.fixture
def cog(world, monkeypatch):
    monkeypatch.setattr(controls_module, 'context_manager', world.cm)
    world.bot._party_state_ready = None
    world.context.add_soloq_user(world.people[1])
    return QueueControls(world.bot)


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
    """The change is saved and shown on the queue even when Discord refuses the reply."""
    interaction = click(world, world.people[1])
    interaction.response.edit_message.side_effect = discord.NotFound(
        SimpleNamespace(status=404, reason='Not Found'), 'Unknown interaction')
    await cog.handle_panel(interaction, 'guests', 'live', ['2'])
    assert world.db.get_party_state(123)['plus_ones'] == {'1': 2}
    assert 'Player1+2' in world.message.edit.call_args.kwargs['content']


async def test_a_press_that_expired_still_joins(cog, world):
    interaction = click(world, world.people[2])
    interaction.response.edit_message.side_effect = discord.NotFound(
        SimpleNamespace(status=404, reason='Not Found'), 'Unknown interaction')
    await cog.handle_button(interaction, 'join')
    assert world.db.get_party_state(123)['soloq'] == [1, 2]
    assert 'Player2' in world.message.edit.call_args.kwargs['content']


async def test_leaving_takes_guests_along(cog, world):
    world.context.set_plus_ones(world.people[1], 2)
    await cog.handle_button(click(world, world.people[1]), 'join')
    assert world.db.get_party_state(123)['plus_ones'] == {}


@pytest.mark.parametrize('presses, soloq, fullstack', [
    (['join'], [1, 2], []), (['join', 'join'], [1], []),
    (['fullstack'], [1], [2]), (['fullstack', 'fullstack'], [1], []),
    (['fullstack', 'join'], [1, 2], []), (['join', 'fullstack'], [1], [2])])
async def test_pressing_joins_switches_and_leaves(cog, world, presses, soloq, fullstack):
    for action in presses:
        await cog.handle_button(click(world, world.people[2]), action)
    state = world.db.get_party_state(123)
    assert (state['soloq'], state['fullstack']) == (soloq, fullstack)


@pytest.mark.parametrize('action', ['join', 'fullstack', 'repost', 'mention'])
async def test_an_old_post_changes_nothing(cog, world, action):
    before = world.context.party_snapshot()
    interaction = click(world, world.people[2], SimpleNamespace(id=5))
    await cog.handle_button(interaction, action)
    assert world.context.party_snapshot() == before
    assert interaction.response.send_message.call_args.kwargs['ephemeral'] is True


@pytest.mark.parametrize('action, values', [
    ('size', ['9']), ('kick', ['1']), ('clear', []), ('schedule', []), ('end', [])])
async def test_a_panel_from_another_session_changes_nothing(cog, world, action, values):
    before = world.context.party_snapshot()
    interaction = click(world, world.people[1])
    await cog.handle_panel(interaction, action, 'previous', values)
    assert world.context.party_snapshot() == before
    redraw = interaction.edit_original_response if action == 'end' else interaction.response.edit_message
    assert 'over' in shown(redraw.call_args.kwargs['view'])
    world.message.edit.assert_not_awaited()


async def test_removing_someone_takes_guests_along(cog, world):
    target = world.people[1]
    world.context.set_plus_ones(target, 2)
    await cog.handle_panel(click(world, world.people[2]), 'kick', 'live', ['1'])
    state = world.db.get_party_state(123)
    assert (state['soloq'], state['plus_ones']) == ([], {})


async def test_guests_need_someone_in_the_queue(cog, world):
    interaction = click(world, world.people[2])
    await cog.handle_panel(interaction, 'guests', 'live', ['3'])
    assert world.context.plus_ones == {}
    assert 'Join the queue first' in shown(interaction.response.edit_message.call_args.kwargs['view'])


async def test_the_time_form_opens_while_the_queue_is_busy(cog, world):
    interaction = click(world, world.people[1])
    async with party_lock(world.context):
        await cog.handle_panel(interaction, 'schedule', 'live', [])
    interaction.response.send_modal.assert_awaited_once()
    interaction.response.defer.assert_not_awaited()


async def test_a_typed_time_wins_and_nothing_typed_is_explained(cog, world):
    interaction = click(world, world.people[1])
    await cog.submit_schedule(interaction, 'live', '  ', None)
    assert 'Pick a delay' in interaction.response.send_message.call_args.args[0]
    await cog.submit_schedule(click(world, world.people[1]), 'live', 'nonsense', '30')
    assert world.context.scheduled_for is None
    await cog.submit_schedule(click(world, world.people[1]), 'live', '', '30')
    assert abs(world.context.scheduled_for - time.time() - 1800) < 5
    assert 'Shooty at <t:' in world.message.edit.call_args.kwargs['content']


async def test_the_panel_lists_the_most_recent_first_and_stays_within_limits(cog, world):
    world.context.bot_soloq_user_set = {
        Person(uid, f'__player_{uid}__'.ljust(32, '_')) for uid in range(1, 41)}
    world.context.last_active = {uid: 1700000000 + uid for uid in range(2, 41)}
    text = shown(controls_module.panel_layout(world.context, world.people[1]))
    assert text.index('<t:1700000040:R>') < text.index('<t:1700000039:R>')
    assert 'and 15 more' in text and len(text) < 4000
    world.context.last_active = {}
    assert 'unknown' in shown(controls_module.panel_layout(world.context, world.people[1]))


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
