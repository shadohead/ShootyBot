"""The menu under private cards: what it offers, and that it survives restarts."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

import faceoff_view
import insight_view
import menu
import stack_view
import trend_view
import trends
from commands.menu_commands import MenuCommands
from menu import (OWN, THEIRS, FaceoffButton, MenuButton, MenuSelect, PersonSelect, Place,
                  PostButton)
from tests.layouts import controls

ME, FRIEND = 2 ** 63 - 1, 700000000000000022        # as long as an id gets


def under(place, viewer=ME):
    """The controls the menu puts under a card."""
    view = discord.ui.LayoutView(timeout=None)
    if place:
        view.place = place
    menu.attach((view, []), viewer)
    return controls(view)


def test_every_page_leads_to_all_the_others():
    for page in OWN:
        found = under(Place(page))
        select = found[f'shooty:menu:to:{page}:0']
        assert [o['value'] for o in select['options']] == list(OWN)
        assert [o['value'] for o in select['options'] if o.get('default')] == [page]
        assert ('shooty:menu:who' in found) == (page == 'stats')
    assert under(None) == {}


def test_somebody_elses_pages_are_about_them():
    found = under(Place('stats', FRIEND, 'overview'))
    select = found[f'shooty:menu:to:stats:{FRIEND}']
    assert [o['value'] for o in select['options']] == list(THEIRS)
    assert f'shooty:post:stats:{FRIEND}:overview' in found
    # The same card is their own to themselves.
    assert [o['value'] for o in under(Place('stats', FRIEND), FRIEND)[
        f'shooty:menu:to:stats:{FRIEND}']['options']] == list(OWN)


def test_only_what_is_something_can_be_posted():
    assert not any('post' in i for i in under(Place('help')))
    assert any('post' in i for i in under(Place('goal', state='')))


async def restored(item):
    match = type(item).__discord_ui_compiled_template__.fullmatch(item.custom_id)
    asked = SimpleNamespace(user=SimpleNamespace(id=ME))
    others = [t for t in menu.DYNAMIC_ITEMS if t is not type(item)]
    assert not any(t.__discord_ui_compiled_template__.fullmatch(item.custom_id) for t in others)
    assert len(item.custom_id) <= 100
    return await type(item).from_custom_id(asked, None, match)


@pytest.mark.parametrize('place', [
    Place('trends', ME, trend_view.TrendState(ME, max(trends.STATS, key=len), tuple(trends.MODES),
                                              'month', '90d').encode()),
    Place('stack', 0, stack_view.StackState(99999).encode()),
    Place('sessions', 0, '0a1b2c3d-0a1b-4c2d-8e3f-0a1b2c3d4e5f'), Place('goal', 0, ''),
    Place('maps', 0, 'Icebox'),
    Place('versus', FRIEND, faceoff_view.State(
        99999, 'all', '0a1b2c3d-0a1b-4c2d-8e3f-0a1b2c3d4e5f', 'assists').encode()),
    *(Place('insights', ME, insight_view.InsightState(ME, view).normalized().encode())
      for view in insight_view.VIEWS)], ids=lambda p: f'{p.page} {p.state}')
async def test_a_page_is_posted_the_way_it_looks(place):
    assert (await restored(PostButton(place))).place == place


async def test_the_rest_comes_back_after_a_restart_too():
    for item in (MenuSelect('stats', ME, ME), PersonSelect(), MenuButton(),
                 FaceoffButton('n', '0a1b2c3d-0a1b-4c2d-8e3f-0a1b2c3d4e5f')):
        assert (await restored(item)).custom_id == item.custom_id


@pytest.mark.parametrize('about, chosen, place', [
    (0, 'goal', Place('goal', ME)), (FRIEND, 'versus', Place('versus', FRIEND)),
    (FRIEND, 'trends', Place('trends', FRIEND)), (FRIEND, 'mine', Place('stats', ME)),
    (FRIEND, 'goal', Place('goal', ME)), (0, 'trends', Place('trends', ME))])
async def test_where_a_choice_leads(about, chosen, place):
    cog = SimpleNamespace(turn=AsyncMock())
    asked = SimpleNamespace(user=SimpleNamespace(id=ME), data={'values': [chosen]},
                            client=SimpleNamespace(get_cog=lambda name: cog))
    await MenuSelect('stats', about, ME).callback(asked)
    cog.turn.assert_awaited_once_with(asked, place)


# --- Who the stack is -----------------------------------------------------------

@pytest.mark.parametrize('valorant, queue, night, stack', [
    (True, (ME, 1, 2), (ME, 8), [ME, 1, 2]), (True, (ME,), (ME, 8), [ME, 8]),
    (True, (1, 2), (ME, 8), [ME, 8]), (True, (), (1, 8), [ME]),
    (True, (ME, 1, 2, 3, 4, 5, 6), (), [ME, 1, 2, 3, 4]),
    (False, (ME, 1, 2), (ME, 8), [ME, 8])])         # those are at the gym together
def test_the_stack_is_whoever_plays_together(monkeypatch, valorant, queue, night, stack):
    saved = MagicMock()
    saved.get_or_create_stack_id.return_value = 7
    users = [SimpleNamespace(id=u, bot=False) for u in queue]
    for name, value in dict(
            database_manager=saved, nights=lambda guild: [SimpleNamespace(players=night)],
            context_manager=SimpleNamespace(contexts={5: SimpleNamespace(users=users)}),
            channel_games=SimpleNamespace(is_valorant=lambda guild, channel: valorant)).items():
        monkeypatch.setattr(f'commands.menu_commands.{name}', value)
    cog = MenuCommands(MagicMock())
    asked = SimpleNamespace(user=SimpleNamespace(id=ME), channel_id=5, guild=None, client=None)
    built = MagicMock()
    monkeypatch.setattr('commands.menu_commands.build_stack_message', built)
    cog.page(Place('stack', ME), asked)[0]()
    saved.get_or_create_stack_id.assert_called_once_with(stack)
    assert built.call_args.args[0] == stack_view.StackState(7)
