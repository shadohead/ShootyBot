"""Coaching, end to end: from the recap's button to a goal the whole channel sees."""

import asyncio
import contextlib
import json
from datetime import datetime, timedelta, timezone
from io import BytesIO
from unittest.mock import AsyncMock

import pytest

import coach_store
import coach_view
import data_manager as dm_module
import replay_store
from round_replay import build
from tests import deaths, seasons
from tests.e2e.fake_discord import CHANNEL, text_of, walk
from tests.e2e.test_queue import (ALEX, MING, launch, media, server,  # noqa: F401
                                  slow_video, videos)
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



# --- Watching a round ----------------------------------------------------------

@pytest.fixture
def watching(coached, videos, monkeypatch):                                 # noqa: F811
    """``coached``, with videos and a picture on the review. ``watching.pictures``
    counts how often one was drawn or looked up."""
    monkeypatch.setattr('replay_view.replay_video.available', lambda: True)
    coached.pictures = AsyncMock(side_effect=lambda *_: BytesIO(b'the picture'))
    monkeypatch.setattr(coach_view.chart_runtime, 'render_cached', coached.pictures)
    return coached


async def my_review(server, client, who=MING, match_id='m119'):             # noqa: F811
    sent = await client.get_channel(CHANNEL).send('recap', view=old_buttons(match_id))
    state = await server.click(who, server.messages[sent.id], 'shooty:review')
    await server.until(lambda: state['followups'], "the review")
    return state['followups'][0]


def files_on(server, message):                                              # noqa: F811
    return sorted(server.uploads[int(message['id'])])


def under_round(message, number):
    """What comes right after a round on a review: a video, a line of text or neither."""
    parts = message['components'][0]['components']
    at = next(n for n, part in enumerate(parts) if part['type'] == 9
              and part['accessory']['custom_id'].split(':')[4] == str(number))
    return {12: 'media', 10: 'text'}.get(parts[at + 1]['type'])


def watch_buttons(message):
    return [c['label'] for c in walk(message['components'])
            if (c.get('custom_id') or '').startswith(('shooty:coach:watch', 'shooty:coach:hide'))]


def without_ids(message):
    return [{k: v for k, v in c.items() if k not in ('id', 'components', 'accessory')}
            for c in walk(message['components'])]


async def test_a_round_plays_inside_the_review(server, watching):           # noqa: F811
    async with watching() as client:
        mine = await my_review(server, client)
        before, posts = without_ids(mine), len(server.messages)
        assert files_on(server, mine) == ['coach.png'] and watch_buttons(mine) == ['Watch', 'Watch']
        drawn = watching.pictures.await_count

        state = await server.click(MING, mine, 'coach:watch:m119:2')
        await server.until(lambda: 'round-2.mp4' in media(mine), "round 2")
        assert under_round(mine, 2) == 'media' and under_round(mine, 1) is None
        assert watch_buttons(mine) == ['Watch', 'Hide']
        # The review around it is what it was, down to the upload of its picture.
        assert files_on(server, mine) == ['coach.png', 'round-2.mp4']
        assert watching.pictures.await_count == drawn
        assert [c for c in without_ids(mine) if 'round-2.mp4' not in str(c) and c['type'] != 2] == [
            c for c in before if c['type'] != 2]

        await server.click(MING, mine, 'coach:watch:m119:1')
        await server.until(lambda: 'round-1.mp4' in media(mine), "round 1")
        assert under_round(mine, 1) == 'media' and under_round(mine, 2) != 'media'
        assert files_on(server, mine) == ['coach.png', 'round-1.mp4']
        assert watch_buttons(mine) == ['Hide', 'Watch']

        await server.click(MING, mine, 'coach:hide:m119:1')
        await server.until(lambda: '.mp4' not in media(mine), "the review alone")
        assert files_on(server, mine) == ['coach.png'] and without_ids(mine) == before
        assert not state['followups'] and len(server.messages) == posts and not server.rejections


async def test_a_review_says_so_while_a_video_is_made(server, watching, slow_video, videos):  # noqa: F811
    async with watching() as client:
        mine = await my_review(server, client)
        await server.click(MING, mine, 'coach:watch:m119:2')
        await server.until(lambda: 'Making the video' in text_of(mine), "word of it")
        assert under_round(mine, 2) == 'text' and files_on(server, mine) == ['coach.png']
        # Whatever is used in the meantime wins: another round, or none after all.
        await server.click(MING, mine, 'coach:watch:m119:1')
        await server.until(lambda: under_round(mine, 1) == 'text', "word of the other")
        assert text_of(mine).count('Making the video') == 1
        await server.click(MING, mine, 'coach:hide:m119:1')
        await server.until(lambda: 'Making the video' not in text_of(mine), "the review alone")
        await server.click(MING, mine, 'coach:watch:m119:2')
        await server.until(lambda: 'Making the video' in text_of(mine), "word of it again")
        slow_video.set()
        await server.until(lambda: 'round-2.mp4' in media(mine), "round 2")
        await asyncio.sleep(.2)
        assert files_on(server, mine) == ['coach.png', 'round-2.mp4']
        assert 'Making the video' not in text_of(mine) and watch_buttons(mine) == ['Watch', 'Hide']
        await server.click(MING, mine, 'menu:to', ['goal'])
        await server.until(lambda: 'Ming, pick a goal' in text_of(mine), "another page")
        assert not server.rejections


async def test_a_round_that_cannot_be_shown_can_be_tried_again(server, watching, videos):  # noqa: F811
    render = videos.render
    videos.render = staticmethod(lambda *_: None)
    async with watching() as client:
        mine = await my_review(server, client)
        await server.click(MING, mine, 'coach:watch:m119:2')
        await server.until(lambda: "couldn't be made" in text_of(mine), "the apology")
        assert under_round(mine, 2) == 'text' and watch_buttons(mine) == ['Watch', 'Watch']
        assert files_on(server, mine) == ['coach.png']
        videos.render = staticmethod(render)
        await server.click(MING, mine, 'coach:watch:m119:2')
        await server.until(lambda: 'round-2.mp4' in media(mine), "round 2")
        assert "couldn't be made" not in text_of(mine)


async def test_a_posted_review_stays_the_same_for_everyone(server, watching):   # noqa: F811
    async with watching() as client:
        mine = await my_review(server, client)
        posts = len(server.visible())
        await server.click(MING, mine, 'shooty:post')
        await server.until(lambda: len(server.visible()) > posts, "the posted review")
        posted = server.visible()[-1]
        before = json.dumps(posted)
        for who, choices in ((ALEX, 'menu:to'), (MING, 'games:pick')):
            state = await server.click(who, posted, 'coach:watch:m119:2')
            await server.until(lambda: state['followups'], "a review of their own")
            copy = state['followups'][0]
            assert private(copy) and 'Ming: ' in text_of(copy) and choices in str(copy)
            assert under_round(copy, 2) == 'media' and 'round-2.mp4' in media(copy)
            assert files_on(server, copy) == ['coach.png', 'round-2.mp4']
            # From there on it is theirs to change.
            await server.click(who, copy, 'coach:watch:m119:1')
            await server.until(lambda: 'round-1.mp4' in media(copy), "round 1")
            assert len(state['followups']) == 1
        assert json.dumps(posted) == before and not server.rejections


async def test_a_copy_of_a_posted_review_waits_for_its_video(server, watching, slow_video):  # noqa: F811
    async with watching() as client:
        posts = len(server.visible())
        await server.click(MING, await my_review(server, client), 'shooty:post')
        await server.until(lambda: len(server.visible()) > posts + 1, "the posted review")
        state = await server.click(ALEX, server.visible()[-1], 'coach:watch:m119:1')
        await server.until(lambda: state['followups'], "a review of their own")
        copy, = state['followups']
        assert private(copy) and under_round(copy, 1) == 'text' and 'Making the' in text_of(copy)
        slow_video.set()
        await server.until(lambda: 'round-1.mp4' in media(copy), "round 1")
        assert files_on(server, copy) == ['coach.png', 'round-1.mp4'] and watch_buttons(copy)[0] == 'Hide'


async def test_a_review_from_before_a_restart_still_plays(server, watching):    # noqa: F811
    async with watching() as client:
        mine = await my_review(server, client)
        # Older ones had the moment in the round as well.
        old = next(c for c in walk(mine['components'])
                   if c.get('custom_id') == 'shooty:coach:watch:m119:2')
        old['custom_id'] += ':1'
    async with watching():
        await server.click(MING, mine, 'coach:watch:m119:2')
        await server.until(lambda: 'round-2.mp4' in media(mine), "round 2")
        assert files_on(server, mine) == ['coach.png', 'round-2.mp4'] and not server.rejections


# --- Where somebody keeps dying ---------------------------------------------------

@pytest.fixture
def dying(watching, monkeypatch):
    """``watching``, with a map on which Ming dies in one place in almost every game."""
    @contextlib.asynccontextmanager
    async def run():
        async with watching() as client:
            deaths.stand_in(monkeypatch, client.db)
            monkeypatch.setattr('maps_view.database_manager', client.db)
            if not replay_store.ranked_on(client.db, deaths.MAP):
                deaths.play(client.db, MING, 14, puuid='red0', deaths=2)
            valorant_client.get_replay.side_effect = (
                lambda match_id: replay_store.load(client.db, match_id))
            yield client
    return run


def watch_ids(message):
    return [c['custom_id'] for c in walk(message['components'])
            if (c.get('custom_id') or '').startswith(('shooty:coach:watch', 'shooty:coach:hide'))]


async def test_a_review_shows_where_its_player_keeps_dying(server, watching, dying):       # noqa: F811
    async with dying() as client:
        mine = await my_review(server, client, match_id='d13')
        assert private(mine) and 'Keeps dying in A Corner' in text_of(mine)
        both = ['coach.png', 'deaths.jpg']
        assert files_on(server, mine) == both
        before, drawn = without_ids(mine), watching.pictures.await_count

        # A round of the habit plays inside the review, and both pictures stay the
        # uploads that they are.
        last = watch_ids(mine)[-1]
        await server.click(MING, mine, last.replace('shooty:', ''))
        await server.until(lambda: '.mp4' in media(mine), "the round")
        assert files_on(server, mine) == [*both, f"round-{last.split(':')[4]}.mp4"]
        assert watch_ids(mine)[-1] == last.replace('watch', 'hide')
        await server.click(MING, mine, watch_ids(mine)[-1].replace('shooty:', ''))
        await server.until(lambda: '.mp4' not in media(mine), "the review alone")
        assert files_on(server, mine) == both and without_ids(mine) == before
        assert watching.pictures.await_count == drawn and not server.rejections


async def test_a_round_of_another_match_in_a_posted_review(server, dying):       # noqa: F811
    async with dying() as client:
        # In the last game nothing happened there, so the rounds are of the one before.
        deaths.play(client.db, MING, 1, puuid='red0', first=14, fights=0)
        mine = await my_review(server, client, match_id='d14')
        assert 'Not once this game' in text_of(mine)
        other = watch_ids(mine)[-1]
        assert other.split(':')[3] == 'd13'
        posts = len(server.visible())
        await server.click(MING, mine, 'shooty:post')
        await server.until(lambda: len(server.visible()) > posts, "the posted review")
        posted = server.visible()[-1]
        before = json.dumps(posted)
        for who in (ALEX, MING):
            state = await server.click(who, posted, other.replace('shooty:', ''))
            await server.until(lambda: state['followups'], "a review of their own")
            copy = state['followups'][0]
            # Still the review of the last game, with the round of the other one in it.
            assert private(copy) and 'Not once this game' in text_of(copy)
            assert files_on(server, copy)[:2] == ['coach.png', 'deaths.jpg'] and '.mp4' in media(copy)
        assert json.dumps(posted) == before and not server.rejections


async def test_the_page_about_their_maps(server, dying):                         # noqa: F811
    async with dying() as client:
        mine = await my_review(server, client, match_id='d13')
        await server.click(MING, mine, 'menu:to', ['maps'])
        await server.until(lambda: 'Ming on Testmap' in text_of(mine), "their maps")
        assert files_on(server, mine) == ['deaths.jpg'] and len(watch_ids(mine)) == 3
        first = watch_ids(mine)[0]
    async with dying():                                     # also after a restart
        await server.click(MING, mine, first.replace('shooty:', ''))
        await server.until(lambda: '.mp4' in media(mine), "the round")
        assert 'deaths.jpg' in files_on(server, mine) and 'Ming on Testmap' in text_of(mine)
        await server.click(MING, mine, 'maps:pick', [deaths.MAP])
        await server.until(lambda: '.mp4' not in media(mine), "the page again")
        posts = len(server.visible())
        await server.click(MING, mine, 'shooty:post')
        await server.until(lambda: len(server.visible()) > posts, "the posted page")
        posted = server.visible()[-1]
        assert 'Ming on Testmap' in text_of(posted) and not watch_ids(posted)
        assert files_on(server, posted) == ['deaths.jpg'] and 'maps:pick' not in str(posted)
        assert len(server.visible()) == posts + 1 and not server.rejections
