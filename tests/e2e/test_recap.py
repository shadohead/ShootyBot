"""A match recap and its page, end to end against the fake Discord."""

import asyncio
import contextlib
import time
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

import chart_runtime
import live_store
import match_tracker
import match_view
import rank_ups
import recap_posts
from database import database_manager
from tests.e2e.fake_discord import CHANNEL, GUILD, text_of, walk
from tests.e2e.test_queue import (  # noqa: F401
    ALEX, MING, SAM, launch, lines, media, open_queue, played, server, settled, videos)
from tests.layouts import old_buttons
from tests import seasons
from tests.matches import FakeArt, game, scored, wipe
from tests.replays import raw_match
from valorant_client import valorant_client

RENDER = chart_runtime.render


@pytest.fixture
def recap(played, monkeypatch):  # noqa: F811
    """The bot running, with a function that posts a match as the tracker does."""
    async def post(client, match, check=None):
        monkeypatch.setattr(chart_runtime, 'render', RENDER)
        monkeypatch.setattr(match_view, 'assets', FakeArt())
        monkeypatch.setattr(recap_posts, 'RECAP_ROUNDS', False)
        monkeypatch.setattr(rank_ups, 'check', check or AsyncMock(return_value=({}, [])))
        valorant_client.record_match_stats_for_players(match, ['red0', 'red1'])
        guild = client.get_channel(CHANNEL).guild
        everyone = match['players']['all_players']
        posts = recap_posts.RecapPosts(client)
        await posts.post(guild, match, [
            {'member': guild.get_member(uid), 'account': {'puuid': p['puuid']}, 'player_data': p}
            for uid, p in zip((MING, ALEX), everyone)])
        return posts
    return post


def views(message):
    return {c['label']: bool(c.get('disabled')) for c in walk(message['components'])
            if c['type'] == 2}


async def test_a_recap_knows_that_it_was_the_best_game_ever(server, played, recap):  # noqa: F811
    async with played() as client:
        match = game('r' * 13, match_id='match-9')
        kills = match['players']['all_players'][0]['stats']['kills']
        rows = seasons.season(120, start=datetime(2025, 1, 1, tzinfo=timezone.utc), puuid='red0')
        rows = [dict(row, kills=kills - 3, match_id=f'old-{n}') for n, row in enumerate(rows)]
        database_manager.store_player_match_light_bulk([('red0', r['match_id'], r) for r in rows])
        await recap(client, match)
        told = str(server.visible()[-1])
        assert told.count(f'Personal best, {kills} kills, was {kills - 3}') == 1


async def test_a_match_ends_and_everyone_can_look_into_it(server, played, recap):  # noqa: F811
    async with played() as client:
        await recap(client, game('rrbrrbrrrrbrrrrr', match_id='match-9'))
        post = server.visible()[-1]
        assert text_of(post) == "🏆 **Victory 13-3** on Testmap" and not server.pings[-1]
        # One picture below the other, as wide as Discord shows them.
        uploads = list(server.uploads[int(post['id'])])
        assert uploads == [f'match-{n + 1}.jpg' for n in range(len(uploads))]
        assert [c['type'] for c in post['components']] == [10, *[12] * len(uploads), 1]
        assert list(views(post)) == ['Match stats', 'My review', 'All rounds', 'Tracker.gg']
        assert 'https://tracker.gg/valorant/match/match-9' in str(post['components'][-1])
        before = str(post)

        # Two people look at different things at once, and the channel sees none of it.
        pages = {}
        for who in (SAM, ALEX):
            state = await server.click(who, post, 'advstats')
            await server.until(lambda: state['followups'], "the page")
            pages[who] = state['followups'][0]
            assert pages[who]['flags'] & 64 and "Testmap: Victory 13-3" in text_of(pages[who])
            assert views(pages[who])['Scores'] and 'match-scores.png' in media(pages[who])
        for label, view in (('Duels', 'duels'), ('Rounds', 'rounds'), ('Team', 'team')):
            await server.click(SAM, pages[SAM], f'shooty:match:{view}')
            await server.until(lambda: f'match-{view}.png' in media(pages[SAM]), view)
            assert [name for name, off in views(pages[SAM]).items() if off] == [label]
        assert 'match-scores.png' in media(pages[ALEX])
        assert str(post) == before and server.visible()[-1] is post


async def test_the_page_tells_who_turned_the_match(server, played, recap):  # noqa: F811
    clutch = ('red', *((5 + i, f'blue{i}', f'red{i + 1}') for i in range(4)),
              *((60 + i, 'red0', f'blue{i}') for i in range(5)))
    async with played() as client:
        await recap(client, scored(raw_match(('red', *wipe('blue')), ('blue', *wipe('red')), clutch,
                                             match_id='match-9')))
        state = await server.click(SAM, server.visible()[-1], 'advstats')
        await server.until(lambda: state['followups'], "the page")
        page = state['followups'][0]
        await server.click(SAM, page, 'shooty:match:rounds')
        await server.until(lambda: 'match-rounds.png' in media(page), "the rounds")
        assert "Play of the match: Ming won a 1v5 in round 3, from 1% to a win" in str(page)


async def test_a_page_survives_a_restart(server, played, recap, monkeypatch):  # noqa: F811
    async with played() as client:
        await recap(client, game('rrb', match_id='match-9'))
        post = server.visible()[-1]
    async with played():
        monkeypatch.setattr(chart_runtime, 'render', RENDER)
        state = await server.click(SAM, post, 'advstats')
        await server.until(lambda: state['followups'], "the page")
        assert 'match-scores.png' in media(state['followups'][0])


async def test_a_recap_from_long_ago_without_a_replay_says_so(server, played):  # noqa: F811
    async with played() as client:
        sent = await client.get_channel(CHANNEL).send('recap', view=old_buttons('gone'))
        state = await server.click(SAM, server.messages[sent.id], 'advstats')
        await server.until(lambda: state['followups'], "the answer")
        assert 'No stats for this match' in text_of(state['followups'][0])
        assert state['followups'][0]['flags'] & 64


async def test_who_can_still_link_an_account_is_asked_to(server, played, recap):  # noqa: F811
    """Only while somebody without one is around, and also once the rounds are there."""
    from replay_posts import _lead_there
    async with played() as client:
        queue = await open_queue(server)
        for uid, count in ((ALEX, 2), (SAM, 3)):
            await recap(client, game('rrb', match_id=f'match-{uid}'))
            assert 'Link my Riot account' not in views(server.visible()[-1])
            await server.react(uid, queue, '👍')
            await server.until(lambda: f'**{count}/5**' in lines(queue), "joined")
        await recap(client, game('rrb', match_id='match-9'))
        post = server.visible()[-1]
        assert list(views(post)) == ['Match stats', 'My review', 'All rounds', 'Tracker.gg',
                                     'Link my Riot account']
        message = await client.get_channel(CHANNEL).fetch_message(int(post['id']))
        await _lead_there(message, 'match-9', 'https://discord.com/channels/1/2')
        await server.until(lambda: 'https://discord.com/channels/1/2' in str(post), "the link")
        assert 'Link my Riot account' in views(post)
        await settled(client)


def late(monkeypatch):
    """Two rank-ups that Henrik only knows of once the recap is there, one after
    the other."""
    monkeypatch.setattr(rank_ups, 'RETRY_SECONDS', 0)
    asked = []

    async def check(squad, match_id):
        asked.append(len(squad))
        found = {MING: 'Gold 2'} if len(asked) == 2 else {ALEX: 'Gold 3'} if len(asked) == 3 else {}
        return found, squad[:3 - len(asked)] if len(asked) < 3 else []
    return check


async def test_whatever_comes_later_joins_the_recap(server, played, recap, monkeypatch):  # noqa: F811
    """The link to the rounds and a rank that wasn't known yet can come at the
    same moment, and Discord only takes a recap as a whole."""
    from replay_posts import _lead_there
    async with played() as client:
        posts = await recap(client, game('r' * 13, match_id='match-9'), check=late(monkeypatch))
        post = server.visible()[-1]
        number, before = int(post['id']), dict(server.uploads[int(post['id'])])
        assert 'ranked up' not in str(post['components'])
        message = await client.get_channel(CHANNEL).fetch_message(number)
        link = 'https://discord.com/channels/1/2'
        await asyncio.gather(*posts._background_tasks, _lead_there(message, 'match-9', link))
        # The pictures are other ones, with both badges, and there are no more of them.
        after = server.uploads[number]
        assert list(after) == list(before) and after != before
        assert after['match-1.jpg'] == before['match-1.jpg']            # nothing new on that one
        said = str(post['components'])
        assert 'ranked up to Gold 2' in said and 'ranked up to Gold 3' in said
        # Everything else is as it was, but for the link that came meanwhile.
        assert text_of(post) == "🏆 **Victory 13-0** on Testmap" and link in said
        assert [c['type'] for c in post['components']] == [10, *[12] * len(after), 1]
        assert list(views(post)) == ['Match stats', 'My review', 'All rounds', 'Tracker.gg']
        assert not any(server.pings)
        # Its buttons still work.
        state = await server.click(SAM, post, 'advstats')
        await server.until(lambda: state['followups'], "the page")


async def test_a_rank_up_that_comes_after_a_restart(server, played, recap, monkeypatch):   # noqa: F811
    """One rank was known in time. The others come while the bot restarts, and later."""
    match = game('r' * 13, match_id='match-9')
    answers = [({}, 2), ({MING: 'Gold 2'}, 1), ({ALEX: 'Gold 3'}, 0)]

    async def check(squad, match_id):
        found, unknown = answers.pop(0)
        return found, squad[:unknown]
    async with played() as client:
        posts = await recap(client, match, check=check)
        post = server.visible()[-1]
    for task in posts._background_tasks:
        task.cancel()                           # it waits for a minute first
    assert 'ranked up' not in str(post['components'])
    monkeypatch.setattr(valorant_client, 'get_match_details', AsyncMock(return_value=match))
    monkeypatch.setattr(rank_ups, 'RETRY_SECONDS', 0)
    for _ in range(2):
        async with played() as client:
            monkeypatch.setattr(valorant_client, 'get_match_details', AsyncMock(return_value=match))
            monkeypatch.setattr(chart_runtime, 'render', RENDER)
            tracker = match_tracker.MatchTracker(client)
            tracker.check_interval = 0
            monkeypatch.setattr(tracker, '_check_all_servers', AsyncMock(side_effect=tracker.stop_tracking))
            await tracker.start_tracking()
            while tracker.posts._background_tasks:
                await asyncio.gather(*tracker.posts._background_tasks)
        said = str(post['components'])
        assert 'ranked up to Gold 2' in said and 'ranked up to Gold 3' in said
        assert not answers                      # the second time there is nothing left to do


async def test_a_recap_goes_out_in_words_where_files_are_not_allowed(server, played, recap,  # noqa: F811
                                                                     monkeypatch):
    """All of it, with its buttons, and a late rank-up is put in words too."""
    async with played() as client:
        server.fail_next.append(('POST', 403))
        posts = await recap(client, game('r' * 13, match_id='match-9'), check=late(monkeypatch))
        post = server.visible()[-1]
        assert [c['type'] for c in post['components']] == [10, 17, 1]
        before = text_of(post)
        for part in ('Victory 13-0', '👥 Squad', '🎆 What stood out', 'Competitive · 22 min'):
            assert part in before
        assert rank_ups.TITLE not in before and not server.uploads.get(int(post['id']))
        assert list(views(post)) == ['Match stats', 'My review', 'All rounds', 'Tracker.gg']
        await asyncio.gather(*posts._background_tasks)
        text = text_of(post)
        assert text.count(rank_ups.TITLE) == 1 and not server.uploads.get(int(post['id']))
        assert text.index('**Gold 2**') < text.index('**Gold 3**') < text.index('👥 Squad')
        assert all(line in text for line in before.split('\n'))
        assert [c['type'] for c in post['components']] == [10, 17, 1]


# --- when Discord doesn't answer ----------------------------------------------

@pytest.fixture
def tracked(played, recap, monkeypatch):  # noqa: F811
    """The bot running, with a tracker that has just been told about a match."""
    @contextlib.asynccontextmanager
    async def run():
        async with played() as client:
            await recap(client, game('rrbrr', match_id='match-8'))
            match = game('bbr', match_id='match-9')
            match['metadata']['game_length'] = 2400
            monkeypatch.setattr(valorant_client, 'get_match_details', AsyncMock(return_value=match))
            tracker, guild = match_tracker.MatchTracker(client), client.get_guild(GUILD)
            tracker.recent_matches[GUILD] = {}
            yield lambda: tracker._found_match(guild, 'match-9')
    return run


async def test_a_recap_discord_did_not_take_comes_later(server, tracked):  # noqa: F811
    async with tracked() as check:
        before = server.visible()
        server.fail_next += [('POST', 503)] * 2             # the card, and then the words
        assert await check() is False and server.visible() == before
        assert await check() is True
        *others, post = server.visible()
        assert others == before and text_of(post) == "💀 **Defeat 1-2** on Testmap"


async def test_the_recap_takes_the_brief_of_its_map_away(server, tracked):  # noqa: F811
    async with tracked() as check:
        brief = server.visible()[-1]
        db = match_tracker.database_manager
        live = live_store.add(db, GUILD, CHANNEL, 'Testmap', [MING])
        live_store.save(db, live._replace(message_id=int(brief['id'])))
        (await valorant_client.get_match_details('match-9'))['metadata']['game_start'] = time.time() - 60
        assert await check() is True
        await server.until(lambda: brief not in server.visible(), "the brief leaves")


@pytest.mark.parametrize('lost', [1, 2], ids=['the card', 'and the words'])
async def test_a_recap_is_there_once_when_only_the_answer_was_lost(server, tracked, lost):  # noqa: F811
    async with tracked() as check:
        before = server.visible()
        server.lose_next = lost
        while not await check():
            pass
        *others, post = server.visible()
        assert others == before and server.uploads[int(post['id'])]

