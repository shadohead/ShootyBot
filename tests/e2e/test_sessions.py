"""The recap of a night, which nobody has to ask for, and looking back at others."""

import contextlib
import io
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

import chart_runtime
import data_manager as dm_module
import match_view
import night_recaps
import player_view
import rank_ups
import recap_posts
import session_card
import session_view
from match_card import Panel
from match_tracker import MatchTracker
from tests import seasons
from tests.e2e.fake_discord import CHANNEL, GUILD, VOICE, text_of, walk
from tests.e2e.test_player import picture, private
from tests.e2e.test_queue import (ALEX, MING, SAM, launch, lines, open_panel, open_queue,  # noqa: F401
                                  server, settled)
from tests.evenings import Person, history, match
from tests.matches import FakeArt, game
from valorant_client import valorant_client

NOW = datetime.now(timezone.utc).replace(microsecond=0)
RENDER = chart_runtime.render
US = [Person(MING, 'Ming', 'red0'), Person(ALEX, 'Alex', 'red1')]


def ago(minutes):
    return NOW - timedelta(minutes=minutes)


@pytest.fixture
def playing(launch, monkeypatch):                            # noqa: F811
    """The bot running, with two people's matches of last week on record."""
    fresh = []

    @contextlib.asynccontextmanager
    async def run():
        async with launch() as client:
            if not fresh:
                for seed, person in enumerate(US, 1):
                    dm_module.data_manager.get_user(person.id).link_valorant_account(
                        person.name, 'NA1', person.puuid)
                    history(client.db, person, seed=seed)
                for k, result in enumerate(((5, 13), (13, 11))):
                    match(client.db, US, ago(7 * 24 * 60 - 50 * k), result, name=f'last-week-{k}')
                fresh.append(True)
            yield client
    monkeypatch.setattr(valorant_client, 'get_recent_competitive_updates', AsyncMock(return_value=[
        dict(match_id=f'tonight-{k}', started_at=ago(at), rr_change=rr, tier_name='Gold 2')
        for k, at, rr in ((2, 60, 21), (1, 100, 20))]))
    monkeypatch.setattr(valorant_client, 'sync_light_matches', AsyncMock(return_value=0))
    monkeypatch.setattr(valorant_client, 'get_mmr', AsyncMock(return_value=None))
    monkeypatch.setattr(valorant_client, 'analyse_match', AsyncMock(return_value=True))
    monkeypatch.setattr(player_view, 'assets', FakeArt())
    monkeypatch.setattr(session_view.coach_recap.assets, 'agent_role', seasons.role_of)
    monkeypatch.setattr(chart_runtime, 'render_cached', AsyncMock(side_effect=lambda _, draw, *spec: (
        [Panel(b'the matches', range(1)), Panel(b'everyone', range(1, 1 + len(spec[0].members)))]
        if draw is session_card.render_session else io.BytesIO(b'picture'))))
    return run


def labels(message):
    return [c['label'] for c in walk(message['components']) if c.get('label')]


def played(client, number, minutes_ago, result=(13, 4)):
    """A match whose own recap is posted already, as the tracker does it."""
    match(client.db, US, ago(minutes_ago), result, name=f'tonight-{number}', seed=number)
    client.db.save_posted_recap(GUILD, f'tonight-{number}')
    client.nights.match_found(client.get_guild(GUILD))


async def both_in(server):                                   # noqa: F811
    queue = await open_queue(server)
    await server.react(ALEX, queue, '👍')
    await server.until(lambda: '**2/5**' in lines(queue), "both are in")
    return queue


async def test_a_restart_in_the_middle_of_a_session_loses_nothing(server, playing, monkeypatch):  # noqa: F811
    """An update may come at any time. A match that ends meanwhile still gets its recap."""
    latest = []
    monkeypatch.setattr(valorant_client, 'get_recent_competitive_updates',
                        AsyncMock(side_effect=lambda *_, **__: latest[:1]))
    monkeypatch.setattr(valorant_client, 'get_match_details',
                        AsyncMock(side_effect=lambda name: game('rrb' + 'r' * 11, match_id=name)))
    monkeypatch.setattr(rank_ups, 'check', AsyncMock(return_value=({}, [])))
    monkeypatch.setattr(recap_posts, 'RECAP_ROUNDS', False)
    monkeypatch.setattr(match_view, 'assets', FakeArt())

    async def look(client):
        """One check for finished matches, by a tracker that just started."""
        monkeypatch.setattr(chart_runtime, 'render', RENDER)
        tracker = MatchTracker(client, client.nights)
        tracker._load_state_from_database()
        await tracker._check_all_servers()
        tracker._save_state_to_database()

    def recaps():
        return [name for post in server.visible() for name in ('match-7', 'match-8')
                if f'tracker.gg/valorant/match/{name}' in str(post)]

    async with playing() as client:
        queue = await both_in(server)
        session = client.contexts.get_context(CHANNEL).current_session_id
        latest.insert(0, dict(match_id='match-7', started_at=ago(45), rr_change=20))
        await look(client)
        assert recaps() == ['match-7']
    latest.insert(0, dict(match_id='match-8', started_at=ago(5), rr_change=20))
    for _ in range(2):
        server.once.clear()             # Discord stops the same post twice for minutes only
        async with playing() as client:
            assert client.contexts.get_context(CHANNEL).current_session_id == session
            await look(client)
            assert recaps() == ['match-7', 'match-8'] and '**2/5**' in lines(queue)


async def test_a_night_is_summed_up_by_itself(server, playing):              # noqa: F811
    async with playing() as client:
        guild, check = client.get_guild(GUILD), client.nights.check
        queue = await both_in(server)
        await server.join_voice(MING)
        played(client, 1, 100)
        await check(guild)
        played(client, 2, 60)                       # which took about half an hour
        await check(guild)
        assert server.visible() == [queue]          # Ming is still there
        await server.join_voice(MING, None)
        await server.until(lambda: guild.get_member(MING).voice is None, "Ming left")
        await check(guild)
        recap = server.visible()[-1]
        assert 'Session recap: 2 wins' in text_of(recap) and server.pings[-1] == set()
        words = picture(recap)
        assert words.count('Won on Ascent') == 2 and 'Ming: ' in words and 'Gold 2 +41 RR' in words
        assert labels(recap) == ['My stats', 'Face-off'] and 'red0' not in str(recap)
        # The queue is as it was: nothing but a person ends one.
        assert '**2/5**' in lines(queue) and server.emojis(queue)
        assert client.contexts.get_context(200).current_session_id
        await check(guild)
        assert server.visible() == [queue, recap]
    async with playing() as client:
        guild = client.get_guild(GUILD)
        await client.nights.check(guild)
        assert server.visible() == [queue, recap]   # not again after a restart
        # One more after all, so there is one recap with everything in it.
        played(client, 3, 21, (13, 2))
        await server.join_voice(ALEX)
        await server.until(lambda: guild.get_member(ALEX).voice, "Alex_ is back")
        await client.nights.check(guild)
        assert server.visible() == [queue, recap]
        await server.typed(MING, '$stend')
        await server.until(lambda: 'Session recap: 3 wins' in text_of(server.visible()[-1]), "all of it")
        await server.until(lambda: len(server.visible()) == 2, "the old one is gone")
        await settled(client)
        assert recap not in server.visible()
        await server.typed(MING, '$stend')          # and there is nothing left to end
        await server.until(lambda: 'No active session' in text_of(server.visible()[-1]), "the answer")


@pytest.mark.parametrize('how', ['typed', 'panel', 'words only'])
async def test_ending_a_session_does_not_wait(server, playing, how):         # noqa: F811
    async with playing() as client:
        await both_in(server)
        panel = await open_panel(server)
        await settled(client)
        played(client, 1, 100)
        played(client, 2, 25)
        if how == 'words only':
            server.fail_next.append(('POST', 403))
        if how == 'panel':
            await server.click(MING, panel, 'b:end')
        else:
            await server.typed(MING, '$stend')
        await server.until(lambda: 'Session recap' in text_of(server.visible()[-1]), "the recap")
        await settled(client)
        recap = server.visible()[-1]
        assert 'Won on Ascent' in (text_of(recap) if how == 'words only' else picture(recap))
        await client.nights.check(client.get_guild(GUILD))
        assert server.visible()[-1] is recap


async def test_one_match_needs_no_recap_of_the_night(server, playing):       # noqa: F811
    async with playing() as client:
        await both_in(server)
        played(client, 1, 100)
        await client.nights.check(client.get_guild(GUILD))
        assert len(server.visible()) == 1
        await server.typed(MING, '$stend')
        await server.until(lambda: 'Session ended' in text_of(server.visible()[-1]), "the end")


async def test_a_night_waits_for_discord(server, playing):                   # noqa: F811
    async with playing() as client:
        guild = client.get_guild(GUILD)
        await both_in(server)
        played(client, 1, 220)
        played(client, 2, 180)
        server.fail_next += [('POST', 503)] * 2     # the picture, and then the words
        await client.nights.check(guild)
        assert len(server.visible()) == 1
        await client.nights.check(guild)
        assert 'Session recap: 2 wins' in text_of(server.visible()[-1])


async def test_looking_back(server, playing):                                # noqa: F811
    async with playing():
        state = await server.slash(ALEX, 'shooty')
        await server.until(lambda: state['followups'], "the menu")
        card = state['followups'][0]
        await server.click(ALEX, card, 'menu:to', ['sessions'])
        await server.until(lambda: '1 win, 1 loss' in picture(card), "the list")
        await server.click(ALEX, card, 'session:open', ['last-week-1'])
        await server.until(lambda: 'Session recap: 1 win, 1 loss' in text_of(card), "the session")
        assert 'All sessions' in labels(card)
        valorant_client.get_recent_competitive_updates.assert_not_called()
        await server.click(ALEX, card, 'shooty:post')
        await server.until(server.visible, "the posted session")
        posted, = server.visible()
        assert not private(posted) and labels(posted) == ['My stats', 'Face-off']
        await server.click(ALEX, card, 'session:list')
        await server.until(lambda: 'Sessions' in text_of(card), "the way back")


TALKING, PLAYING, LEAGUE = 'in voice', 'VALORANT', 'League of Legends'


@pytest.mark.parametrize('since, before, now, over', [
    # Nothing was ever seen of anybody.
    (20, {}, {}, False), (100, {}, {}, True),
    # They have the game open, or only one of them still does.
    (100, {}, {MING: [PLAYING], ALEX: [PLAYING]}, False),
    (200, {}, {MING: [PLAYING], ALEX: [PLAYING]}, True),
    (16, {MING: [PLAYING], ALEX: [PLAYING]}, {MING: [PLAYING]}, True),
    (10, {MING: [PLAYING], ALEX: [PLAYING]}, {}, False),
    # They closed it and still talk, or it was only ever seen of one of them.
    (16, {MING: [PLAYING, TALKING], ALEX: [PLAYING, TALKING]},
     {MING: [TALKING], ALEX: [TALKING]}, True),
    (16, {MING: [PLAYING, TALKING], ALEX: [TALKING]}, {MING: [TALKING], ALEX: [TALKING]}, False),
    # They left voice, one of them, or somebody who was there alone.
    (16, {MING: [TALKING], ALEX: [TALKING]}, {MING: [TALKING]}, True),
    (10, {MING: [TALKING], ALEX: [TALKING]}, {}, False),
    (16, {ALEX: [TALKING]}, {}, True), (16, {ALEX: [TALKING]}, {ALEX: [TALKING]}, False),
    (100, {ALEX: [TALKING]}, {ALEX: [TALKING]}, True),
    # They are in voice because of another game.
    (16, {MING: [TALKING], ALEX: [TALKING]},
     {MING: [TALKING, LEAGUE], ALEX: [TALKING, LEAGUE]}, True)])
async def test_when_a_night_is_over(server, playing, since, before, now, over):          # noqa: F811
    """``since`` its last match, in minutes. ``before`` and ``now`` are what is seen
    of people while they play it and after it."""
    async with playing() as client:
        guild = client.get_guild(GUILD)

        async def look(seen):
            for uid in (MING, ALEX):
                there = seen.get(uid, [])
                games = [what for what in there if what != TALKING]
                await server.join_voice(uid, VOICE if TALKING in there else None)
                await server.plays(uid, *games)
                member = guild.get_member(uid)
                await server.until(lambda: [a.name for a in member.activities] == games and bool(
                    member.voice and member.voice.channel) == (TALKING in there), "it shows")
        length = 17 * session_view.sessions.ROUND.total_seconds() / 60
        played(client, 1, 60 + since + length)
        await look(before)
        night, = client.nights._owed(guild)
        assert not client.nights._is_over(night, guild)     # there is only one match
        played(client, 2, since + length)
        await look(now)
        night, = client.nights._owed(guild)
        assert night.last == 'tonight-2' and client.nights._is_over(night, guild) == over


async def test_only_nights_the_bot_followed_are_news(server, playing):       # noqa: F811
    async with playing() as client:
        guild = client.get_guild(GUILD)
        for number in (1, 2):
            match(client.db, US, ago(300 - 50 * number), (13, 4), name=f'elsewhere-{number}')
        assert client.nights._owed(guild) == []     # last week's isn't either
        client.db.save_posted_recap(GUILD + 1, 'elsewhere-1')
        assert client.nights._owed(guild) == []
        client.db.save_posted_recap(GUILD, 'elsewhere-1')
        assert [n.last for n in client.nights._owed(guild)] == ['elsewhere-2']
        client.db.save_night_recap(GUILD, 200, 5, 'elsewhere-2')
        assert client.nights._owed(guild) == []
        assert night_recaps.MIN_MATCHES == 2
