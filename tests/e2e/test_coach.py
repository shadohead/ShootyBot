"""Coaching, end to end: from the recap's button to a goal the whole channel sees."""

import contextlib
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

import coach_store
import coach_view
import data_manager as dm_module
from round_replay import build
from tests import seasons
from tests.e2e.fake_discord import CHANNEL, text_of
from tests.e2e.test_queue import ALEX, MING, launch, server  # noqa: F401
from tests.layouts import old_buttons
from tests.replays import raw_match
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
            dm_module.data_manager.get_user(MING).link_valorant_account('Ming', 'NA1', 'red0')
            seasons.store(client.db, MING, seasons.season(120, start=NOW - timedelta(days=60)), 'red0')
            yield client
    monkeypatch.setattr(valorant_client, 'sync_light_matches', AsyncMock(return_value=0))
    monkeypatch.setattr(valorant_client, 'get_replay', AsyncMock(
        side_effect=lambda match_id: build(match) if match_id == 'm119' else None))
    monkeypatch.setattr(coach_view.assets, 'agent_role', seasons.role_of)
    monkeypatch.setattr('replay_view.replay_video.available', lambda: False)
    monkeypatch.setattr(coach_view.chart_runtime, 'render_cached', AsyncMock(return_value=None))
    return run


def private(message):
    return bool(message['flags'] & 64)


async def test_from_a_recap_to_a_goal_that_is_reached(server, coached):         # noqa: F811
    async with coached() as client:
        sent = await client.get_channel(CHANNEL).send('recap', view=old_buttons('m119'))
        recap = server.messages[sent.id]
        before = json.dumps(recap)

        # Both can press it, and each gets their own.
        state = await server.click(MING, recap, 'shooty:review')
        await server.until(lambda: state['followups'], "Ming's review")
        mine = state['followups'][0]
        assert private(mine) and 'Form ' in text_of(mine) and 'Round 1' in text_of(mine)
        state = await server.click(ALEX, recap, 'shooty:review')
        await server.until(lambda: state['followups'], "Alex_'s review")
        assert private(state['followups'][0]) and "hasn't linked" in text_of(state['followups'][0])
        assert 'shooty:link' in str(state['followups'][0])
        assert json.dumps(recap) == before

        # Posting it is up to whose it is.
        await server.click(MING, mine, 'shooty:post')
        await server.until(lambda: server.visible()[-1] is not recap, "the posted review")
        posted = server.visible()[-1]
        assert 'Ming: ' in text_of(posted) and 'shooty:games:pick' not in str(posted)
        # Pressing it again and again in the meantime would not post more of them.
        assert len(server.visible()) == 2

        # A round opens beside the review.
        state = await server.click(MING, mine, 'coach:watch:m119:2')
        await server.until(lambda: state['followups'], "the replay")
        assert private(state['followups'][0]) and 'Round 2' in text_of(state['followups'][0])

        # The others are a choice away, and so is the goal.
        await server.click(MING, mine, 'games:pick', ['m100'])
        await server.until(lambda: 'shooty:replay:m100' in str(mine), "another game")
        await server.click(MING, mine, 'menu:to', ['goal'])
        await server.until(lambda: 'Ming, pick a goal' in text_of(mine), "the goals")
        await server.click(MING, mine, 'shooty:coach:goal', ['fdr'])
        await server.until(lambda: "Ming's goal" in text_of(mine), "the goal")

        # Twenty games on, whoever looks first settles it.
        goal = coach_store.latest(client.db, MING)
        with client.db._get_connection() as conn:
            conn.execute("UPDATE player_goals SET started_at=?",
                         ((goal.goal.started_at - timedelta(days=19)).isoformat(),))
        seasons.store(client.db, MING, seasons.season(
            20, seed=5, start=NOW - timedelta(days=50), first=120, first_deaths=0.04), 'red0')
        await server.click(MING, mine, 'menu:to', ['games'])
        await server.until(lambda: 'games:pick' in str(mine), "the last game")
        await server.click(MING, mine, 'menu:to', ['goal'])
        await server.until(lambda: 'Goal reached!' in text_of(mine), "the verdict")
        await server.click(MING, mine, 'shooty:post')
        await server.until(lambda: len(server.visible()) == 3, "the posted goal")
        card = server.visible()[-1]
        assert 'Goal reached!' in text_of(card)

        # Others open their own from there without touching it.
        before = json.dumps(card)
        state = await server.click(ALEX, card, 'coach:go:open')
        await server.until(lambda: state['followups'], "Alex_'s goal")
        assert private(state['followups'][0]) and json.dumps(card) == before

