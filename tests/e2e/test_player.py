"""The stats card, the comparison and the leaderboard, end to end."""

import contextlib
import io
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

import data_manager as dm_module
import player_view
from tests import seasons
from tests.e2e.fake_discord import text_of, walk
from tests.e2e.test_queue import ALEX, MING, launch, server  # noqa: F401
from tests.matches import FakeArt
from valorant_client import valorant_client

GOLD = dict(tier='Gold 2', rr=48, rr_change=19, peak='Platinum 1')


def picture(message):
    return ' '.join(item['description'] for c in walk(message['components'])
                    for item in c.get('items', []))


def private(message):
    return bool(message['flags'] & 64)


@pytest.fixture
def ranked(launch, monkeypatch):                             # noqa: F811
    """The bot running, with Ming's and Alex_'s ranked games on record."""
    @contextlib.asynccontextmanager
    async def run():
        async with launch() as client:
            for module in ('database', 'valorant_client', 'trend_view', 'player_view'):
                monkeypatch.setattr(sys.modules[module], 'database_manager', client.db)
            for module in ('valorant_client', 'player_view'):
                monkeypatch.setattr(sys.modules[module], 'data_manager', dm_module.data_manager)
            start = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=60)
            for seed, (who, name) in enumerate(((MING, 'Ming'), (ALEX, 'Alex')), 1):
                puuid = f'p-{name}'
                dm_module.data_manager.get_user(who).link_valorant_account(name, 'NA1', puuid)
                rows = seasons.season(60, seed, start=start, puuid=puuid)
                seasons.store(client.db, who, rows, puuid)
                client.db.store_player_match_stats_bulk([(puuid, r['match_id'], dict(
                    r, weapon_kills={'Vandal': 5 * seed}, clutches_attempted={'1v1': 1},
                    clutches_won={}, extra={'analysis_version': seasons.trends.ANALYSIS_VERSION,
                                            'analysis_valid': True})) for r in rows])
            yield client
    monkeypatch.setattr(valorant_client, 'sync_light_matches', AsyncMock(return_value=0))
    monkeypatch.setattr(valorant_client, 'get_mmr', AsyncMock(return_value=GOLD))
    monkeypatch.setattr(player_view, 'assets', FakeArt())
    monkeypatch.setattr(player_view.chart_runtime, 'render_cached',
                        AsyncMock(side_effect=lambda *_: io.BytesIO(b'picture')))
    return run


async def test_the_card_and_its_views(server, ranked):       # noqa: F811
    async with ranked():
        state = await server.slash(MING, 'shootystats')
        await server.until(lambda: state['followups'], "the card")
        card = state['followups'][0]
        assert picture(card).startswith('Ming, last 20 games, Gold 2 48 RR') and not private(card)
        await server.click(MING, card, 'player:arsenal')
        await server.until(lambda: 'Vandal: 300 kills' in picture(card), "the guns")
        # Somebody else looks around in a copy of their own.
        state = await server.click(ALEX, card, 'player:places')
        await server.until(lambda: state['followups'], "a private copy")
        assert private(state['followups'][0]) and 'Vandal' in picture(card)


async def test_old_names_still_work_when_typed(server, ranked):               # noqa: F811
    async with ranked():
        slash = {c['name'] for c in server.commands['global']}
        assert {'shootystats', 'shootycompare', 'shootyleaderboard'} <= slash
        assert not slash & {'shootystatsdetailed', 'shootyrank', 'shootyfun', 'shootystatshelp',
                            'shootyweaponstats', 'Valorant rank'}
        for typed, start in (('$shootyrank', 'Ming, last 20'), ('$shootyfun', 'Ming, 60 games'),
                             ('$shootystatsdetailed', 'Ming, last 20'),
                             ('$shootyweaponstats vandal', 'Vandal (kills a game)'),
                             ('$shootyleaderboard first duels', 'First duels')):
            seen = len(server.visible())
            await server.typed(MING, typed)
            await server.until(lambda: any(picture(m).startswith(start) for m in
                                           server.visible()[seen:]), typed)


async def test_two_players(server, ranked):                  # noqa: F811
    async with ranked():
        state = await server.user_menu(MING, 'Compare with me', ALEX)
        await server.until(lambda: state['followups'], "the comparison")
        assert private(state['followups'][0])
        assert picture(state['followups'][0]).startswith('Alex_ against Ming.')


async def test_anyone_can_change_the_leaderboard(server, ranked):             # noqa: F811
    async with ranked():
        state = await server.slash(MING, 'shootyleaderboard')
        await server.until(lambda: state['followups'], "the leaderboard")
        board = state['followups'][0]
        assert picture(board).startswith('KDA')
        await server.click(ALEX, board, 'shooty:leaderboard:gun', ['Vandal'])
        await server.until(lambda: '1. Alex_: 10.0' in picture(board), "a gun")
        choices = await server.autocomplete(MING, 'shootyleaderboard', 'rank_by', 'pha')
        assert [c['value'] for c in choices] == ['Phantom']


async def test_without_an_account_there_is_a_way_to_link_one(server, launch, monkeypatch):    # noqa: F811
    async with launch():
        state = await server.slash(MING, 'shootystats')
        await server.until(lambda: state['followups'], "the card")
        card = state['followups'][0]
        assert "hasn't linked" in text_of(card)
        _, form = (await server.click(MING, card, 'shooty:link'))['responses'][0]
        assert form['custom_id']
