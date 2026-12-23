"""A match recap and its page, end to end against the fake Discord."""

import asyncio
import contextlib
from unittest.mock import AsyncMock

import pytest

import chart_runtime
import match_squad
import match_tracker
import match_view
import rank_ups
import recap_posts
from tests.e2e.fake_discord import CHANNEL, GUILD, text_of, walk
from tests.e2e.test_queue import (  # noqa: F401
    ALEX, MING, SAM, launch, media, played, server, videos)
from tests.matches import FakeArt, game
from valorant_client import valorant_client

RENDER = chart_runtime.render


@pytest.fixture
def recap(played, monkeypatch):  # noqa: F811
    """The bot running, with a function that posts a match as the tracker does."""
    async def post(client, match):
        monkeypatch.setattr(chart_runtime, 'render', RENDER)
        monkeypatch.setattr(match_view, 'assets', FakeArt())
        monkeypatch.setattr(recap_posts, 'context_manager', client.contexts)
        monkeypatch.setattr(recap_posts, 'database_manager', client.db)
        monkeypatch.setattr(match_squad, 'database_manager', client.db)
        monkeypatch.setattr(recap_posts, 'RECAP_ROUNDS', False)
        monkeypatch.setattr(rank_ups, 'check', AsyncMock(return_value=({}, [])))
        valorant_client.record_match_stats_for_players(match, ['red0', 'red1'])
        guild = client.get_channel(CHANNEL).guild
        everyone = match['players']['all_players']
        await recap_posts.RecapPosts(client).post(guild, match, [
            {'member': guild.get_member(uid), 'account': {'puuid': p['puuid']}, 'player_data': p}
            for uid, p in zip((MING, ALEX), everyone)])
    return post


def views(message):
    return {c['label']: bool(c.get('disabled')) for c in walk(message['components'])
            if c['type'] == 2}


async def test_a_match_ends_and_everyone_can_look_into_it(server, played, recap):  # noqa: F811
    async with played() as client:
        await recap(client, game('rrbrrbrrrrbrrrrr', match_id='match-9'))
        post = server.visible()[-1]
        assert post['content'] == "🏆 **Victory 13-3** on Testmap"
        assert [c['label'] for c in walk(post['components']) if c['type'] == 2] == [
            'Match stats', 'My review', 'All rounds']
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
    from replay_posts import recap_view
    async with played() as client:
        sent = await client.get_channel(CHANNEL).send('recap', view=recap_view('gone'))
        state = await server.click(SAM, server.messages[sent.id], 'advstats')
        await server.until(lambda: state['followups'], "the answer")
        assert 'No stats for this match' in text_of(state['followups'][0])
        assert state['followups'][0]['flags'] & 64


# --- bringing a match back ----------------------------------------------------

@pytest.fixture
def two_matches(played, recap, monkeypatch):  # noqa: F811
    """The bot running after two matches: a win that was posted, then a loss that
    was not."""
    matches = {'match-8': game('rrbrr', match_id='match-8'), 'match-9': game('bbr', match_id='match-9')}
    matches['match-9']['metadata']['game_start'] += 3600

    @contextlib.asynccontextmanager
    async def run():
        async with played() as client:
            await recap(client, matches['match-8'])
            valorant_client.record_match_stats_for_players(matches['match-9'], ['red0', 'red1'])
            monkeypatch.setattr(valorant_client, 'get_match_details',
                                AsyncMock(side_effect=lambda match_id, **_: matches.get(match_id)))
            monkeypatch.setattr(valorant_client, 'get_recent_competitive_updates',
                                AsyncMock(return_value=[]))
            yield client
    return run


def rounds_link(message):
    return next(c for c in walk(message['components']) if c.get('label') == 'All rounds').get('url')


async def test_a_match_comes_back_with_everything_under_it(server, two_matches, videos):  # noqa: F811
    async with two_matches():
        state = await server.slash(MING, 'shootymatch')
        await server.until(lambda: state['followups'], "the recap")
        post = state['followups'][0]
        assert post['content'] == "💀 **Defeat 1-2** on Testmap" and not post['flags'] & 64
        await server.until(lambda: server.in_thread(post), "its rounds")
        assert 'Rounds to watch' in text_of(server.visible()[-1])
        assert str(server.visible()[-1]['message_reference']['message_id']) == post['id']
        await server.until(lambda: rounds_link(post), "the link")
        assert rounds_link(post).endswith(f"/{post['id']}")

        # Asked for again, whoever's it is, it leads to the same thread.
        count = len(server.messages)
        state = await server.slash(ALEX, 'shootymatch')
        await server.until(lambda: state['followups'], "the recap again")
        assert rounds_link(state['followups'][0]) == rounds_link(post)
        await asyncio.sleep(.2)
        assert len(server.messages) == count + 1 and len(server.threads) == 1

        # An older one, of somebody else's.
        await server.typed(SAM, '$shootymatch Alex_ 1')
        await server.until(lambda: 'Victory 4-1' in server.visible()[-1]['content'],
                           "the match before")
        await server.until(lambda: len(server.threads) == 2, "its thread")


@pytest.mark.parametrize('typed, content', [
    ('shootymatch', 'Defeat 1-2'), ('shootylastmatch', 'Defeat 1-2'),
    ('shootyreplay 1', 'Victory 4-1')])
async def test_someone_without_an_account_gets_the_servers_matches(  # noqa: F811
        server, two_matches, typed, content):
    """And the commands this one replaces work when typed."""
    async with two_matches():
        before = server.visible()
        await server.typed(SAM, f'${typed}')
        await server.until(lambda: server.visible() != before, "the recap")
        post = server.visible()[len(before)]
        assert content in post['content'], text_of(post)
        await server.until(lambda: server.in_thread(post), "its rounds")


async def test_a_match_that_cannot_be_brought_back(server, two_matches):  # noqa: F811
    async with two_matches():
        for asked, expected in (('Ming 9', 'has 3 saved matches'),
                                ('Ming 2', "couldn't be loaded"),
                                ('Sam', "hasn't linked")):
            await server.typed(MING, f'$shootymatch {asked}')
            await server.until(lambda: expected in text_of(server.visible()[-1]), expected)
        assert not server.threads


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
            monkeypatch.setattr(match_tracker, 'database_manager', client.db)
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
        assert others == before and post['content'] == "💀 **Defeat 1-2** on Testmap"


@pytest.mark.parametrize('lost', [1, 2], ids=['the card', 'and the words'])
async def test_a_recap_is_there_once_when_only_the_answer_was_lost(server, tracked, lost):  # noqa: F811
    async with tracked() as check:
        before = server.visible()
        server.lose_next = lost
        while not await check():
            pass
        *others, post = server.visible()
        assert others == before and server.uploads[int(post['id'])]


async def test_a_match_comes_back_where_the_bot_cannot_read_the_channel(server, two_matches):  # noqa: F811
    """The recap was there, and an error under it all the same."""
    async with two_matches():
        server.fail_next.append(('GET', 403))
        state = await server.slash(MING, 'shootymatch')
        await server.until(lambda: state['followups'], "the recap")
        await server.until(lambda: not server.fail_next, "the refusal")
        await asyncio.sleep(.2)
        post, = state['followups']
        assert post['content'] == "💀 **Defeat 1-2** on Testmap" and rounds_link(post) is None
