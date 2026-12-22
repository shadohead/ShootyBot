"""Coaching, end to end: from the recap's button to a goal shared with the channel."""

import contextlib
import json
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import discord
import pytest

import coach_store
import coach_view
import data_manager as dm_module
from round_replay import build
from tests import seasons
from tests.e2e.fake_discord import CHANNEL, text_of, walk
from tests.e2e.test_queue import ALEX, MING, launch, server  # noqa: F401
from tests.replays import FakeAssets, raw_match
from valorant_client import valorant_client

NOW = datetime.now(timezone.utc).replace(microsecond=0)


@pytest.fixture
def coached(launch, monkeypatch):                            # noqa: F811
    """The bot running, with 120 ranked games of Ming's on record."""
    match = raw_match(('red', (5, 'red0', 'blue0'), (7, 'red0', 'blue1'), (9, 'red0', 'blue2')),
                      ('blue', (9, 'blue0', 'red0'), (30, 'blue1', 'red1')), match_id='m119')

    @contextlib.asynccontextmanager
    async def run():
        async with launch() as client:
            for module in ('database', 'valorant_client', 'replay_view', 'trend_view', 'coach_view'):
                monkeypatch.setattr(sys.modules[module], 'database_manager', client.db)
            monkeypatch.setattr(sys.modules['valorant_client'], 'data_manager', dm_module.data_manager)
            dm_module.data_manager.get_user(MING).link_valorant_account('Ming', 'NA1', 'red0')
            seasons.store(client.db, MING, seasons.season(120, start=NOW - timedelta(days=60)), 'red0')
            yield client
    monkeypatch.setattr(valorant_client, 'sync_light_matches', AsyncMock(return_value=0))
    monkeypatch.setattr(valorant_client, 'get_replay', AsyncMock(
        side_effect=lambda match_id: build(match) if match_id == 'm119' else None))
    monkeypatch.setattr('replay_view.assets', FakeAssets())
    monkeypatch.setattr(coach_view.assets, 'agent_role', seasons.role_of)
    monkeypatch.setattr(coach_view.replay_video, 'available', lambda: False)
    monkeypatch.setattr(coach_view.chart_runtime, 'render_cached', AsyncMock(return_value=None))
    return run


def private(message):
    return bool(message['flags'] & 64)


async def test_from_a_recap_to_a_goal_that_is_shared(server, coached):         # noqa: F811
    async with coached() as client:
        view = discord.ui.View(timeout=None)
        view.add_item(coach_view.ReviewButton('m119'))
        sent = await client.get_channel(CHANNEL).send('recap', view=view)
        recap = server.messages[sent.id]
        before = json.dumps(recap)

        # Both can press it, and each sees only their own.
        state = await server.click(MING, recap, 'shooty:review')
        await server.until(lambda: state['followups'], "Ming's review")
        mine = state['followups'][0]
        assert private(mine) and 'Form ' in text_of(mine) and 'Round 1' in text_of(mine)
        state = await server.click(ALEX, recap, 'shooty:review')
        await server.until(lambda: state['followups'], "Alex_'s review")
        assert private(state['followups'][0]) and '/shootylink' in text_of(state['followups'][0])
        assert json.dumps(recap) == before

        # A round opens beside the review.
        state = await server.click(MING, mine, 'coach:watch:m119:2')
        await server.until(lambda: state['followups'], "the replay")
        assert private(state['followups'][0]) and 'Round 2' in text_of(state['followups'][0])

        state = await server.slash(MING, 'shootycoach')
        await server.until(lambda: state['followups'], "the coach")
        card = state['followups'][0]
        assert private(card) and 'Pick a goal' in text_of(card)
        await server.click(MING, card, 'shooty:coach:goal', ['fdr'])
        await server.until(lambda: 'Your goal' in text_of(card), "the goal")

        # Twenty games on, whoever looks first settles it.
        goal = coach_store.latest(client.db, MING)
        with client.db._get_connection() as conn:
            conn.execute("UPDATE player_goals SET started_at=?",
                         ((goal.goal.started_at - timedelta(days=19)).isoformat(),))
        seasons.store(client.db, MING, seasons.season(
            20, seed=5, start=NOW - timedelta(days=50), first=120, first_deaths=0.04), 'red0')
        state = await server.slash(MING, 'shootycoach')
        await server.until(lambda: state['followups'], "the verdict")
        card = state['followups'][0]
        assert 'You did it' in text_of(card)
        state = await server.click(MING, card, 'coach:go:share')
        await server.until(lambda: state['followups'], "the shared goal")
        shared = state['followups'][0]
        assert not private(shared) and 'Ming reached a goal' in text_of(shared)
        await server.until(lambda: any(c.get('label') == 'Shared' for c in walk(card['components'])),
                           "the button to be used up")

        # Others can start their own from there without touching it.
        before = json.dumps(shared)
        state = await server.click(ALEX, shared, 'coach:go:open')
        await server.until(lambda: state['followups'], "Alex_'s goal")
        assert private(state['followups'][0]) and json.dumps(shared) == before


async def test_a_typed_command_leads_somewhere_private(server, coached):       # noqa: F811
    async with coached():
        await server.typed(MING, '$shootycoach')
        await server.until(lambda: server.visible(), "a button")
        post = server.visible()[-1]
        state = await server.click(MING, post, 'coach:go:open')
        await server.until(lambda: state['followups'], "the coach")
        assert private(state['followups'][0]) and 'Pick a goal' in text_of(state['followups'][0])
