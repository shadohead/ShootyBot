"""Ending a session and looking back at it, end to end."""

import contextlib
import io
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

import data_manager as dm_module
import player_view
import session_view
from tests import seasons
from tests.e2e.fake_discord import CHANNEL, text_of, walk
from tests.e2e.test_player import picture, private
from tests.e2e.test_queue import ALEX, MING, launch, lines, open_queue, server, settled  # noqa: F401
from tests.evenings import Person, history, match, session
from tests.matches import FakeArt
from valorant_client import valorant_client

NOW = datetime.now(timezone.utc).replace(microsecond=0)
US = [Person(MING, 'Ming', 'red0'), Person(ALEX, 'Alex', 'red1')]


@pytest.fixture
def playing(launch, monkeypatch):                            # noqa: F811
    """The bot running, with last week's session of two people on record."""
    @contextlib.asynccontextmanager
    async def run():
        async with launch() as client:
            for module in ('database', 'valorant_client', 'coach_recap', 'coach_view', 'trend_view',
                           'replay_posts'):
                monkeypatch.setattr(sys.modules[module], 'database_manager', client.db)
            monkeypatch.setattr(sys.modules['valorant_client'], 'data_manager', dm_module.data_manager)
            for seed, person in enumerate(US, 1):
                dm_module.data_manager.get_user(person.id).link_valorant_account(
                    person.name, 'NA1', person.puuid)
                history(client.db, person, seed=seed)
            week_ago = NOW - timedelta(days=7)
            session(client.db, US, week_ago, week_ago + timedelta(hours=2), CHANNEL, 'last-week')
            for k, result in enumerate(((5, 13), (13, 11))):
                match(client.db, US, week_ago + timedelta(minutes=10 + 50 * k), result)
            yield client
    monkeypatch.setattr(valorant_client, 'get_recent_competitive_updates', AsyncMock(return_value=[
        dict(match_id='tonight', started_at=NOW, rr_change=21, tier_name='Gold 2')]))
    monkeypatch.setattr(player_view, 'assets', FakeArt())
    monkeypatch.setattr(session_view.coach_recap.assets, 'agent_role', seasons.role_of)
    monkeypatch.setattr(player_view.chart_runtime, 'render_cached',
                        AsyncMock(side_effect=lambda *_: io.BytesIO(b'picture')))
    return run


def labels(message):
    return [c['label'] for c in walk(message['components']) if c.get('label')]


@pytest.mark.parametrize('how', ['pictures allowed', 'words only'])
async def test_a_session_from_start_to_recap(server, playing, how):          # noqa: F811
    async with playing() as client:
        queue = await open_queue(server)
        await server.react(ALEX, queue, '👍')
        await server.until(lambda: '**2/5**' in lines(queue), "both are in")
        await settled(client)
        match(client.db, US, NOW, (13, 4), name='tonight')
        if how == 'pictures allowed':
            await server.slash(MING, 'stend')
        else:
            server.fail_next.append(('POST', 403))
            await server.typed(MING, '$stend')
        await server.until(lambda: 'Session recap' in text_of(server.visible()[-1]), "the recap")
        recap = server.visible()[-1]
        assert 'Session recap: 1 win' in text_of(recap) and '2 players' in text_of(recap)
        words = picture(recap) if how == 'pictures allowed' else text_of(recap)
        assert 'Won on Ascent' in words and 'Ming: ' in words and 'Gold 2 +21 RR' in words
        assert 'red0' not in str(recap)


async def test_looking_back(server, playing):                                # noqa: F811
    async with playing():
        state = await server.slash(ALEX, 'shootyhistory')
        await server.until(lambda: state['followups'], "the list")
        card = state['followups'][0]
        assert not private(card) and '2 players: 1 win, 1 loss' in picture(card)
        # Somebody else opens it for themselves.
        state = await server.click(MING, card, 'session:open', ['last-week'])
        await server.until(lambda: state['followups'], "a private copy")
        assert private(state['followups'][0]) and 'Session recap' in text_of(state['followups'][0])
        assert 'Sessions' in text_of(card)
        await server.click(ALEX, card, 'session:open', ['last-week'])
        await server.until(lambda: 'Session recap: 1 win, 1 loss' in text_of(card), "the session")
        assert labels(card)[-1] == 'All sessions'
        await server.click(ALEX, card, 'session:list')
        await server.until(lambda: 'Sessions' in text_of(card), "the way back")
    valorant_client.get_recent_competitive_updates.assert_not_called()
