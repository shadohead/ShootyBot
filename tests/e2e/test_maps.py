"""What to do on a map, from the menu and from a match, end to end."""

import contextlib
from unittest.mock import AsyncMock

import discord
import pytest

import chart_runtime
import config
import player_view
import replay_store
from match_view import AdvancedStatsButton
from tests import maps
from tests.e2e.fake_discord import CHANNEL, text_of
from tests.e2e.test_player import options, picture, private
from tests.e2e.test_queue import ALEX, MING, SAM, launch, server  # noqa: F401
from tests.e2e.test_recap import RENDER, views
from tests.matches import FakeArt
from valorant_client import valorant_client
from vstats import Everyone

PLAN = ['attack.jpg', 'attack-deaths.jpg', 'defense.jpg', 'defense-deaths.jpg']


@pytest.fixture
def mapped(launch, monkeypatch, tmp_path):                   # noqa: F811
    """The bot running, with the games Ming and Alex_ had on two maps, and with all
    there is on the site about the first."""
    @contextlib.asynccontextmanager
    async def run(games=6):
        async with launch() as client:
            monkeypatch.setattr(config, 'VSTATS', True)
            maps.stand_in(monkeypatch, client.db, maps.rich(Everyone(tmp_path / 'vstats.json')))
            for module in ('our_maps_view', 'replay_view'):
                monkeypatch.setattr(f'{module}.database_manager', client.db)
            people = {MING: 'me', ALEX: 'you'}
            maps.save(client.db, [maps.usual()] * games, people)
            maps.save(client.db, [maps.replay([('red',)] * 4, name='Elsewhere')] * bool(games),
                      people, name='Elsewhere')
            monkeypatch.setattr(chart_runtime, 'render', RENDER)
            yield client
    for name, answer in (('sync_light_matches', 0), ('get_mmr', None), ('get_match_details', None)):
        monkeypatch.setattr(valorant_client, name, AsyncMock(return_value=answer))
    monkeypatch.setattr(player_view, 'assets', FakeArt())
    return run


def uploads(server, message):                                # noqa: F811
    return list(server.uploads[int(message['id'])])


async def our_maps(server, who=MING):                        # noqa: F811
    state = await server.slash(who, 'shooty')
    await server.until(lambda: state['followups'], "the menu")
    card = state['followups'][0]
    await server.click(who, card, 'menu:to', ['ourmaps'])
    await server.until(lambda: 'menu:to:ourmaps' in str(card['components']), "our maps")
    return card


async def test_a_map_from_the_menu(server, mapped):          # noqa: F811
    async with mapped():
        card = await our_maps(server)
        assert private(card) and text_of(card).startswith('### 🧭 Testmap\n')
        assert uploads(server, card) == PLAN
        said = picture(card)
        for words in ('Attack: Plant A here. 80% won, rest of A 70%.', 'Attack: Careful in A Main.',
                      'Defense: Hold A Site.', 'next to where you do'):
            assert words in said, words
        assert '**Wins the most:** Sage 53%' in text_of(card) and 'by vstats.gg' in text_of(card)
        assert list(options(card, 'ourmaps:pick').items()) == [('Testmap', 'Testmap'),
                                                               ('Elsewhere', 'Elsewhere')]
        # Nothing is known about the other, and there's a way back.
        await server.click(MING, card, 'ourmaps:pick', ['Elsewhere'])
        await server.until(lambda: 'Elsewhere\n' in text_of(card), "the other map")
        assert 'Nothing to say about this one yet' in text_of(card) and 'shooty:post' not in str(card)
        await server.click(MING, card, 'ourmaps:pick', ['Testmap'])
        await server.until(lambda: uploads(server, card) == PLAN, "the first map again")
        # Shown to everyone it can only be looked at.
        await server.click(MING, card, 'shooty:post')
        await server.until(server.visible, "the posted card")
        posted, = server.visible()
        assert uploads(server, posted) == PLAN and 'ourmaps:pick' not in str(posted)
        assert not any(puuid in str(posted) for puuid in ('stranger-', "'me'", "'you'"))


async def test_a_card_from_before_a_restart_still_turns(server, mapped):     # noqa: F811
    async with mapped():
        card = await our_maps(server)
    async with mapped(games=0):
        await server.click(MING, card, 'ourmaps:pick', ['Elsewhere'])
        await server.until(lambda: 'Elsewhere\n' in text_of(card), "the other map")


async def test_without_games_together_it_says_so(server, mapped):            # noqa: F811
    async with mapped(games=0):
        card = await our_maps(server, SAM)
        assert 'No ranked games together yet' in text_of(card) and 'shooty:post' not in str(card)


async def test_a_match_is_looked_back_on(server, mapped, monkeypatch):       # noqa: F811
    async with mapped() as client:
        async def saved(match_id):
            return replay_store.load(client.db, match_id)
        monkeypatch.setattr(valorant_client, 'get_replay', saved)
        view = discord.ui.LayoutView(timeout=None)
        view.add_item(discord.ui.ActionRow(AdvancedStatsButton('testmap-0')))
        await client.get_channel(CHANNEL).send(view=view)
        post, = server.visible()
        state = await server.click(ALEX, post, 'advstats')
        await server.until(lambda: state['followups'], "the page")
        page = state['followups'][0]
        assert private(page) and views(page)['Map'] is False
        await server.click(ALEX, page, 'match:map')
        await server.until(lambda: uploads(server, page) == ['match-map.png'], "the map")
        assert picture(page) == 'Map of this match' and views(page)['Map'] is True
